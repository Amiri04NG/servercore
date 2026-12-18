import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from monitor import Hardware


class HardwareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hw = Hardware(self.root, self.root)
        (self.root/'net').mkdir()
        (self.root/'pressure').mkdir()

    def write(self, n):
        (self.root/'stat').write_text(f'cpu0 {25*n} 0 0 {75*n} 0 0 0 0 0 0\n')
        (self.root/'net/dev').write_text(f'eth0: {200*n} 1 2 3 0 0 0 0 {100*n} 1 1 1 0 0 0 0\n')
        (self.root/'diskstats').write_text(
            f'8 0 sda {2*n} 0 {4*n} {8*n} {2*n} 0 {6*n} {4*n} 1 {100*n} 0\n')
        (self.root/'pressure/memory').write_text('some avg10=1.53 avg60=2.3\n')

    @patch('monitor.time.monotonic', side_effect=[100,102,104,121])
    def test_rates_and_resets(self, clock):
        self.write(1)
        first = self.hw.sample()
        self.assertIsNone(first['net'][0]['rx'])
        self.write(2)
        d = self.hw.sample()
        self.assertEqual(d['cores']['0'],25)
        self.assertEqual(d['net'][0]['rx'],100)
        self.assertEqual(d['net'][0]['tx'],50)
        self.assertEqual(d['devices'][0],dict(name='sda',queue=1,read=1024,write=1536,
                                               iops=2,latency=3,busy=5,ops=4,elapsed=12))
        self.assertEqual(d['pressure']['memory'],1.53)
        self.write(0)
        self.assertIsNone(self.hw.sample()['net'][0]['rx'])
        self.write(3)
        self.assertNotIn('iops',self.hw.sample()['devices'][0])

    def test_missing_and_optional_sensors(self):
        self.assertEqual(self.hw.sample()['net'],[])
        hw = self.root/'class/hwmon/hwmon0'
        hw.mkdir(parents=True)
        (hw/'name').write_text('coretemp')
        (hw/'temp1_input').write_text('42700')
        self.hw.next_inventory = 0
        self.assertEqual(self.hw.sample()['temperatures'],[['coretemp','temp1',42.7]])
