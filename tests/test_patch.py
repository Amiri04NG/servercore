import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import monitor
import features
from tools.bump_patch import bump


class MainVersion(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/'VERSION').write_text('2.0.1')
        self.panel=features.Features(self.root,self.root,MagicMock())

    def test_rollover(self):
        for old,new in [('2.0.9','2.1.0'),('2.0.10','2.1.0'),('2.1.0','2.1.1'),('2.1.9','2.2.0')]:
            (self.root/'VERSION').write_text(old)
            self.assertEqual(bump(self.root,'Next update'),new)
            self.assertTrue(monitor.newer(new,old))

    def test_bump(self):
        self.assertEqual(bump(self.root,'Next update'),'2.0.2')
        self.assertIn('## 2.0.2',(self.root/'CHANGELOG.md').read_text())

    @patch('monitor.main_version',side_effect=['2.0.1','2.0.2',OSError()])
    def test_manual_refresh_and_install(self,lookup):
        self.assertFalse(self.panel.post('refresh',{})['available'])
        data=self.panel.post('refresh',{})
        self.assertTrue(data['available'])
        self.assertNotIn('notes',data['branch'])
        self.assertTrue(self.panel.has_update)
        failed=self.panel.check_main()
        self.assertTrue(failed['available'])
        self.assertIn('error',failed['branch'])
        self.assertEqual(lookup.call_count,3)
        self.panel.version='2.0.2'
        self.assertFalse(self.panel.get('updates','')['available'])

    @patch('monitor.subprocess.check_output',side_effect=OSError())
    @patch('monitor.urllib.request.urlopen')
    def test_version_response_and_fallback(self,fetch,git):
        fetch.return_value.__enter__.return_value.read.side_effect=[b'bad',b'2.0.2\n']
        self.assertEqual(monitor.main_version(),'2.0.2')
        self.assertEqual(fetch.call_count,2)

    @patch('monitor.subprocess.check_output',return_value='a'*40+'\trefs/heads/main\n')
    @patch('monitor.urllib.request.urlopen')
    def test_version_pinned_to_main(self,fetch,git):
        fetch.return_value.__enter__.return_value.read.return_value=b'2.0.3\n'
        self.assertEqual(monitor.main_version(),'2.0.3')
        self.assertIn('/'+'a'*40+'/VERSION',fetch.call_args.args[0].full_url)

    @patch('monitor.subprocess.check_output',side_effect=OSError())
    @patch('monitor.urllib.request.urlopen')
    def test_stale_first_response(self,fetch,git):
        fetch.return_value.__enter__.return_value.read.side_effect=[b'2.0.1',b'2.0.3']
        self.assertEqual(monitor.main_version(),'2.0.3')

    @patch('monitor.main_version',return_value='2.0.0')
    def test_older_than_install_is_not_a_success(self,lookup):
        self.assertIn('error',self.panel.check_main()['branch'])

    def test_cached_notes_are_omitted(self):
        for key in ('main_version','release'):
            self.panel.db.put(key,dict(tag='2.0.2',notes='Old release text'))
        result=self.panel.releases()
        for key in ('branch','release'):
            self.assertNotIn('notes',result[key])
            self.assertTrue(result[key]['available'])

    def test_process_share_of_total_ticks_and_ram(self):
        proc=monitor.Processes()
        path=MagicMock()
        path.parent.name='42'
        fields=['0']*22
        fields[11]='100'
        fields[19]='9'
        fields[21]=str(monitor.G//monitor.os.sysconf('SC_PAGE_SIZE'))
        path.read_text.return_value='42 (worker) '+' '.join(fields)
        proc.last={('42','9'):60}
        with patch.object(Path,'glob',return_value=[path]):
            row=proc.sample(400,4)['cpu'][0]
        self.assertEqual(row['cpu'],10)
        self.assertEqual(row['ram_pct'],25)
