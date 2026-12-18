import tempfile
import unittest
from pathlib import Path
import monitor


class Budget(unittest.TestCase):
    def test_limit_trims_only_old_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=monitor.Store(Path(tmp)/'test.sqlite3')
            db.put('prefs',{'ttl':30})
            db.event('notice','retained')
            for i in range(2):
                db.record([dict(t=3600+i*60,cpu=10,disk=30,ram=30,disk_used=2)])
            db.history_budget=1
            db.record([dict(t=3800,cpu=20,disk=30,ram=30,disk_used=2)])
            self.assertEqual(db.get('prefs'),{'ttl':30})
            self.assertEqual(db.event_page()['total'],1)
            self.assertEqual(db.footprint()['oldest'],3780)
            self.assertEqual(db.explore('cpu','',1,3800)['samples'],1)

    def test_event_origin_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=monitor.Store(Path(tmp)/'test.sqlite3')
            db.event('alert','High CPU','cpu')
            self.assertEqual(db.event_page()['events'][0]['source'],'cpu')
            with db.db() as conn:
                conn.execute('DELETE FROM events')
                self.assertEqual(conn.execute('SELECT count(*) FROM event_source').fetchone()[0],0)
