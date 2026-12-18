import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import monitor
import features


class Release224(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=monitor.Store(self.root/'data.db')

    def test_exact_traffic_across_retries(self):
        obj=features.Features.__new__(features.Features)
        obj.db=self.db
        sample=dict(t=3600,cpu=3,ram=50,disk=80,disk_used=24,
                    hardware=dict(net=[dict(name='eth0',transfer=[200,100,2])]))
        self.db.record([sample])
        self.db.record([sample,dict(sample,t=3602)])
        with patch('monitor.time.time',return_value=3610):
            result=obj.get('traffic','device=eth0&hours=1')
        self.assertEqual((result['rx'],result['tx'],result['seconds']),(400,200,4))
        self.assertIsNone(self.db.traffic('eth1',1,3610)['rx'])
        with self.assertRaises(ValueError):
            self.db.traffic('eth0',4,3610)

    def test_diagnostics_need_continuous_observations(self):
        check=monitor.Diagnostics()
        row=dict(cpu=93,hardware=dict(pressure=dict(cpu=19,memory=0,io=8),wait=dict(steal=1)))
        for i in range(4):
            self.assertFalse(check.update(dict(row,t=i*2),monitor.DEFAULTS)['findings'])
        result=check.update(dict(row,t=8),monitor.DEFAULTS)
        self.assertEqual({x['metric'] for x in result['findings']},{'cpu_wait','io'})
        self.assertFalse(check.update(dict(row,t=20),monitor.DEFAULTS)['findings'])
        self.assertIn('cpu',check.update(dict(cpu=50,t=22),monitor.DEFAULTS)['missing'])

    def test_noisy_growth_is_not_a_deadline(self):
        for i in range(48):
            self.db.record([dict(t=time.time()-(48-i)*3600,cpu=3,ram=5,disk=40,disk_used=10+i%2*4+i/100)])
        result=self.db.forecast(10)
        self.assertGreater(result['growth'],0)
        self.assertFalse(result['reliable'])
        self.assertIsNone(result['days'])

    def test_device_metadata_and_reset(self):
        drive=self.root/'block/vda'
        (drive/'queue').mkdir(parents=True)
        (drive/'queue/rotational').write_text('0')
        (drive/'size').write_text('2097152')
        (self.root/'net').mkdir()
        hw=monitor.Hardware(self.root,self.root)
        with patch('monitor.time.monotonic',side_effect=[1,3,5]):
            for n in (1,3,0):
                (self.root/'net/dev').write_text('eth0: '+' '.join([str(n)]*16))
                h=hw.sample()
                self.assertEqual(h['drives'][0]['capacity'],1)
                self.assertEqual(h['net'][0]['transfer'],[2,2,2] if n==3 else None)
