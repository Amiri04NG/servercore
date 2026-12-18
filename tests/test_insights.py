import tempfile
import unittest
from pathlib import Path
import monitor


def sample(t, cpu):
    return dict(cpu=cpu,ram=50,disk=80,disk_used=24,t=t,
                hardware=dict(net=[dict(name='eth0',rx=cpu*1024,tx=2)],load=[2],
                              devices=[dict(name='sda',iops=4)],wait=dict(steal=1)))


class Insights(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=monitor.Store(Path(tmp.name)/'db')

    def test_device_and_previous(self):
        self.db.record([sample(3600,12)])
        self.db.record([sample(7200,10),sample(7202,40)])
        self.db.record([sample(7140,70)])
        result=self.db.explore('rx','eth0',1,7202)
        self.assertEqual(result['minutes'],2)
        self.assertEqual(result['stats']['mean'],40*1024)
        self.assertEqual(result['stats']['previous'],12*1024)
        self.assertEqual(result['stats']['p95'],70*1024)
        self.assertEqual(result['stats']['peak_time'],7140)
        self.assertEqual(self.db.explore('cpu','',1,7202)['stats']['previous'],12)
        self.assertEqual(self.db.explore('rx','eth1',1,7202)['points'],[])
        self.assertEqual(self.db.explore('iops','sda',1,7202)['stats']['mean'],4)

    def test_gap_and_limits(self):
        with self.assertRaises(ValueError):
            self.db.explore('invalid','',1)
        with self.assertRaises(ValueError):
            self.db.explore('cpu','',48)
        self.db.record([sample(60,12)])
        self.db.record([sample(monitor.DAY*31,82)])
        with self.db.db() as db:
            self.assertEqual(db.execute('select min(t) from telemetry').fetchone()[0],monitor.DAY*31)

    def test_deviation_warmup_and_recovery(self):
        detector=monitor.Deviations()
        for i in range(60):
            self.assertFalse(detector.update(sample(i*2,20))['ready'])
        for i in range(5):
            self.assertFalse(detector.update(sample(120+i*2,70))['items'])
        self.assertEqual(detector.update(sample(130,70))['items'][0]['metric'],'cpu')
        self.assertFalse(detector.update(sample(132,22))['items'])
        self.assertFalse(detector.update(sample(200,88))['ready'])

    def test_drm_and_wait(self):
        root=Path(self.db.path).parent
        dev=root/'class/drm/card0/device'
        dev.mkdir(parents=True)
        (dev/'vendor').write_text('0x1002')
        (dev/'gpu_busy_percent').write_text('76')
        hw=monitor.Hardware(root,root)
        (root/'stat').write_text('cpu 0 0 0 0 0 0 0 0')
        hw.sample()
        (root/'stat').write_text('cpu 15 0 0 75 4 0 0 6')
        row=hw.sample()
        self.assertEqual(row['gpus'][0]['usage'],76)
        self.assertEqual(row['wait'],dict(steal=6,iowait=4))
        self.assertEqual(monitor.smart_snapshot(root/'absent'),[])
