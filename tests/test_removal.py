import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import upgrade


class Removal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = []
        self.backup = 'var/backups/servercore-main-1797207668925232334/VERSION'
        self.owned = ['opt/servercore/server.py', 'var/lib/servercore/password-v2.json',
                      'usr/local/bin/ServerCore', 'usr/local/sbin/servercore-uninstall',
                      'var/www/servercore-v2-acme',
                      'var/log/apache2/servercore-access.log.1.gz', self.backup,
                      'etc/servercore/release-signers', 'run/servercore-update.status']
        self.other = ['var/backups/servercore-manual/file', 'var/www/servercore-acme/site',
                      'etc/apache2/sites-enabled/other.conf', 'var/log/apache2/other.log']
        for filename in self.owned + self.other + ['etc/passwd','etc/group','usr/sbin/ufw']:
            if filename.startswith('var/www/servercore-v2'):
                (self.root/filename/'.well-known/acme-challenge').mkdir(parents=True)
            else:
                self.file(filename)
        for unit in upgrade.UNITS:
            self.file('etc/systemd/system/'+unit)
        for name in ['servercore-panel.conf', 'servercore-acme.conf']:
            self.file('etc/apache2/sites-available/'+name)
            (self.root/'etc/apache2/sites-enabled'/name).symlink_to('../sites-available/'+name)
        self.hosts = ['panel.example.org', 'shared.example.org']
        for host in self.hosts:
            self.file('etc/letsencrypt/renewal/'+upgrade.admin.certificate_name(host)+'.conf')
        self.file(self.other[2], upgrade.admin.certificate_name(self.hosts[1]))

    def file(self, name, content=''):
        p = self.root/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)

    def run_cmd(self, *args):
        self.calls.append(args)
        return ("ufw allow 80/tcp comment 'ServerCore ACME'\n"
                "ufw allow 22/tcp comment 'ServerCore SSH safety'\n"
                "ufw allow 23456/tcp comment 'ServerCore panel'\n"
                "ufw allow 34567/tcp comment 'Other'")

    def test_scoped_cleanup(self):
        upgrade.purge(self.root, self.run_cmd, self.hosts, 'servercore-v2-acme')
        for name in self.owned:
            self.assertFalse((self.root/name).exists(), name)
        for name in self.other:
            self.assertTrue((self.root/name).exists(), name)
        self.assertEqual([a[4] for a in self.calls if a[:2] == ('ufw','--force')], ['23456/tcp'])
        self.assertEqual([a[3] for a in self.calls if a[0] == upgrade.admin.CERTBOT],
                         [upgrade.admin.certificate_name(self.hosts[0])])
        self.assertFalse(list((self.root/'etc/systemd/system').iterdir()))

    def test_default_webroot_with_leftovers(self):
        web = self.root/'var/www/servercore-acme'
        (web/'site').unlink()
        self.file('var/www/servercore-acme/.well-known/acme-challenge/token')
        self.file('var/www/servercore-acme-backup-123/site')
        self.file('etc/nginx/backup.conf', 'root /var/www/servercore-acme-backup-123;')
        (web/'link').symlink_to(web.parent/'servercore-acme-backup-123')
        upgrade.purge(self.root, self.run_cmd, self.hosts, web.name)
        self.assertFalse(web.exists())
        self.assertTrue((web.parent/'servercore-acme-backup-123/site').is_file())
        self.assertTrue((web.parent/'servercore-v2-acme').is_dir())

    def test_keep_shared_webroot(self):
        self.file('etc/letsencrypt/renewal/other.conf', 'webroot_path = /var/www/servercore-acme,')
        upgrade.purge(self.root, self.run_cmd, self.hosts, 'servercore-acme')
        self.assertTrue((self.root/'var/www/servercore-acme/site').is_file())

    def test_apache_failure_restores_links(self):
        for command in ('configtest', 'reload'):
            def fail(*args):
                if command in args:
                    raise RuntimeError(command)
            with self.assertRaises(RuntimeError):
                upgrade.purge(self.root, fail, self.hosts, 'servercore-v2-acme')
            for name in ['servercore-panel.conf', 'servercore-acme.conf']:
                self.assertTrue((self.root/'etc/apache2/sites-enabled'/name).is_file())
            self.assertTrue((self.root/self.backup).exists())

    def test_cancel(self):
        with patch('os.geteuid',return_value=0), patch('builtins.input',return_value='y'), patch.object(upgrade,'purge') as purge:
            self.assertEqual(upgrade.uninstall(), 2)
            purge.assert_not_called()

    def test_menu(self):
        script = (ROOT/'servercore').read_text()
        menu = script[script.index('show_menu()'):script.index('read_menu_choice()')]
        self.assertEqual(re.findall(r'menu_item (\d)',menu),list('123456780'))
        self.assertEqual(re.findall(r'^        (\d)\)',script,re.M),list('123456780'))
        self.assertIn("0 'Exit'",menu)
        self.assertIn("7 'Uninstall ServerCore'",menu)
        self.assertIn("8 'Signed Release'",menu)
        subprocess.run(['bash','-n',str(ROOT/'servercore')],check=True)
