import tempfile
import unittest
from pathlib import Path
import monitor
from features import Features


def reading(t,ms,ops):
    return dict(t=t,cpu=40,ram=50,disk=80,disk_used=24,hardware=dict(devices=[
        dict(name='sda',elapsed=ms,ops=ops,latency=ms/ops if ops else None)]))


class Accuracy(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'metrics.sqlite3'
        self.db=monitor.Store(self.path)

    def test_latency_weights_and_retry(self):
        a,b=reading(3600,100,1),reading(3602,99,99)
        self.db.record([a])
        self.db.record([a,b])
        self.db.record([reading(3604,0,0)])
        r=self.db.explore('op_latency','sda',1,3610)
        self.assertAlmostEqual(r['stats']['mean'],1.99)
        self.assertEqual((r['operations'],r['samples'],r['partial']),(100,2,1))
        self.assertAlmostEqual(self.db.explore('latency','sda',1,3610)['stats']['mean'],50.5)

    def test_prior_coverage(self):
        self.db.record([reading(3600,100,1),reading(3602,99,99)])
        self.db.record([reading(7200,10,5)])
        r=self.db.explore('op_latency','sda',1,7202)
        self.assertEqual(r['previous_samples'],2)
        self.assertAlmostEqual(r['stats']['previous'],1.99)
        self.assertIsNone(self.db.explore('cpu','',720,7202)['previous_samples'])

    def test_idle_is_not_zero_latency(self):
        self.db.record([reading(3600,0,0)])
        self.assertEqual(self.db.explore('op_latency','sda',1,3602)['points'],[])

    def test_inbox_restart_and_concurrent_arrival(self):
        obj=Features.__new__(Features)
        obj.db=self.db
        self.db.event('login','security')
        self.db.event('notice','old')
        page=self.db.event_page()
        self.db.event('error','new')
        self.assertEqual(obj.post('read-alerts',dict(snapshot=page['snapshot'])),dict(unread=1))
        db=monitor.Store(self.path)
        self.assertEqual([x['seen'] for x in db.event_page()['events']],[0,1])
        self.assertEqual(db.event_page(True)['events'][0]['seen'],0)
        with db.db() as conn:
            conn.execute('DELETE FROM events')
            self.assertEqual(conn.execute('SELECT count(*) FROM read_events').fetchone()[0],0)
        with self.assertRaises(ValueError):
            obj.post('read-alerts',dict(snapshot=-1))
