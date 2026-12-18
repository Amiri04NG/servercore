import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import admin
import monitor
import upgrade


def reading(t, v):
    return dict(t=t, cpu=v, disk=50, disk_used=1, ram=20,
                hardware=dict(wait=dict(steal=v)))


class Foundation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_restart_and_retry(self):
        path = self.root/'history'
        a, b = reading(3600, 10), reading(3602, 30)
        monitor.Store(path).record([a])
        store = monitor.Store(path)
        store.record([a, b])
        store.record([b])
        for key in ('cpu', 'steal'):
            result = store.explore(key, '', 1, 3604)
            self.assertEqual(result['samples'], 2)
            self.assertEqual(result['expected'], 1800)
            self.assertEqual(result['stats']['mean'], 20)
            self.assertEqual(list(result['points'][0][1:]), [20,10,30])

    def test_missing_is_not_recovery(self):
        dev = monitor.Deviations()
        for i in range(66):
            result = dev.update(reading(2*i, 1 if i<60 else 30))
        self.assertIn('steal', dev.active)
        absent = reading(132, 1)
        absent['hardware'] = {}
        self.assertIn('steal', dev.update(absent)['unknown'])
        self.assertIn('steal', dev.active)
        dev.update(reading(134, 1))
        self.assertNotIn('steal', dev.active)

    def test_legacy_credentials(self):
        old, verifier = self.root/'old', self.root/'hash'
        old.touch()
        with patch.multiple(admin, LOGIN_INFO_FILE=old, PASSWORD_FILE=verifier):
            with self.assertRaises(RuntimeError):
                admin.remove_saved_password()
            self.assertTrue(old.exists())
            verifier.write_text(json.dumps(dict(salt='a'*32, hash='b'*64)))
            admin.remove_saved_password()
            self.assertFalse(old.exists())
            self.assertTrue(verifier.exists())

    def test_timer_migration(self):
        unit = self.root/'renew.service'
        unit.write_text(admin.LEGACY_RENEW)
        with patch.object(admin,'RENEW_UNIT',unit), patch.object(admin,'independent_renewal') as enabled, patch.object(admin,'run') as run:
            enabled.return_value = False
            admin.migrate_renewal()
            run.assert_not_called()
            enabled.return_value = True
            admin.migrate_renewal()
            run.assert_called_once_with(admin.SYSTEMCTL,'daemon-reload')
            self.assertEqual(unit.read_text().strip(), Path('systemd/servercore-certbot-renew.service').read_text().strip())

    def test_shared_webroot(self):
        other = self.root/'var/www/servercore-acme/other.txt'
        other.parent.mkdir(parents=True)
        other.write_text('keep')
        (self.root/'etc').mkdir()
        (self.root/'etc/passwd').touch()
        (self.root/'etc/group').touch()
        upgrade.purge(self.root, lambda *args: None, [], 'servercore-acme')
        self.assertEqual(other.read_text(),'keep')

    def test_installer(self):
        script = Path('install.sh').read_text()
        self.assertNotIn('disable --now snap.certbot',script)
        self.assertNotIn('login-info.json',script)

    def test_scoped_renewal(self):
        config = dict(domain='example.org',port=23456,path='abcdefghij')
        with patch.object(admin,'state',return_value={'current':config}), patch.object(admin,'run') as run:
            admin.renew_current()
            run.assert_called_once_with(admin.CERTBOT,'renew','--quiet','--cert-name',
                                        admin.certificate_name('example.org'),timeout=240)

    def test_history_retry(self):
        import features
        import sqlite3
        from unittest.mock import Mock
        obj = features.Features.__new__(features.Features)
        obj.batch = [reading(3600,10)]
        obj.db = Mock()
        obj.db.record.side_effect = [sqlite3.OperationalError('busy'), None]
        self.assertFalse(obj.flush())
        self.assertTrue(obj.history_error)
        self.assertEqual(len(obj.batch),1)
        self.assertTrue(obj.flush())
        self.assertFalse(obj.history_error)
        self.assertEqual(obj.batch,[])
