import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from features import Features


class EventPages(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v=Features(Path(tmp.name),ROOT,None)

    def seed(self,count):
        with self.v.db.db() as db:
            for i in range(count):
                for kind in ('notice','login'):
                    db.execute('INSERT INTO events VALUES(?,?,?)',(100+i//3,kind,str(i)))

    def test_preview_and_every_page(self):
        self.seed(64)
        for scope in ('alerts','security'):
            preview=self.v.security('',{}) if scope=='security' else self.v.get('preferences','')
            self.assertEqual(preview['total'],64)
            self.assertEqual(len(preview['events']),10)
            self.assertEqual(preview['events'][0]['info'],'63')
            ids=[]
            for n,size in enumerate([25,25,14],1):
                data=self.v.get('events',f'scope={scope}&page={n}')
                self.assertEqual(data['pages'],3)
                self.assertEqual(len(data['events']),size)
                self.assertTrue(all((r['kind']=='login')==(scope=='security') for r in data['events']))
                ids.extend(int(r['info']) for r in data['events'])
            self.assertEqual(ids,list(reversed(range(64))))

    def test_arrival_does_not_shift_pages(self):
        self.seed(26)
        first=self.v.get('events','scope=alerts&page=1')
        self.v.db.event('notice','new')
        second=self.v.get('events','scope=alerts&page=2&snapshot='+str(first['snapshot']))
        self.assertEqual([r['info'] for r in second['events']],['0'])
        self.assertEqual(self.v.get('events','scope=alerts&page=0')['events'][0]['info'],'new')

    def test_empty_short_and_invalid_pages(self):
        self.assertEqual(self.v.get('events','scope=security&page=1')['events'],[])
        self.seed(10)
        self.assertEqual(self.v.get('events','scope=alerts&page=90')['page'],0)
        self.v.db.event('notice','new')
        self.assertEqual(self.v.get('events','scope=alerts&page=90')['page'],1)
        for query in ('scope=bad','scope=alerts&page=-1','scope=alerts&snapshot=bad'):
            with self.assertRaises(ValueError):
                self.v.get('events',query)
