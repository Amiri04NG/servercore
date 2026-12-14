import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import features


class LocationTests(unittest.TestCase):
    def setUp(self):
        self.panel=features.Features.__new__(features.Features)
        self.panel.prefs={'country':''}
        self.panel.next_location_check=0
        self.panel.public_ip=''
        self.panel.outbound_country=''

    @patch('features.egress_country')
    @patch('features.monitor.country',return_value='FI')
    def test_local_and_manual_do_not_call_remote(self, local, lookup):
        self.panel.locate({'ip':'example'},100)
        self.panel.prefs['country']='DE'
        self.panel.locate({},100000)
        lookup.assert_not_called()
        local.assert_called_once_with('example')

    @patch('features.monitor.country',return_value='')
    @patch('features.egress_country',return_value='FI')
    def test_lookup_cached_for_day(self, lookup, local):
        self.panel.locate({},100)
        self.panel.locate({},86499)
        lookup.assert_called_once_with()
        self.assertEqual(self.panel.outbound_country,'FI')

    @patch('features.urllib.request.urlopen')
    def test_location_response(self, request):
        body=request.return_value.__enter__.return_value.read
        body.return_value=b'colo=HEL\nloc=FI\n'
        self.assertEqual(features.egress_country(),'FI')
        self.assertEqual(request.call_args.args[0].full_url,'https://www.cloudflare.com/cdn-cgi/trace')
        body.return_value=b'loc=XX\n'
        self.assertEqual(features.egress_country(),'')
        request.side_effect=TimeoutError()
        self.assertEqual(features.egress_country(),'')
