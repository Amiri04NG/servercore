import os
import subprocess
import tempfile
import unittest
from pathlib import Path
import upgrade


class Reinstall(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.base=self.root/'opt/ServerCore'
        self.legacy=self.root/'var/www/servercore-acme'
        (self.legacy/'.well-known/acme-challenge').mkdir(parents=True)
        for f in ('passwd','group'):
            path=self.root/'etc'/f
            path.parent.mkdir(exist_ok=True)
            path.touch()
        self.script=Path('install.sh').read_text()

    def install_layout(self):
        # Exercise installer fragments without invoking useradd, systemd or Certbot.
        script=self.script
        init=script[script.index('HOME_DIR='):script.index('CERT_NAME=""')]
        reserve=script[script.index('for reserved in'):script.index('[[ ! -e /etc/apache2')]
        create=script[script.index('# Reserve only'):script.index('if [[ -f "$SCRIPT_DIR/server.py"')]
        dirs=script[script.index('mkdir -m 0750 --'):script.index('log "Enabling Apache')]
        units=script[script.index('for unit in',script.index('UNITS_INSTALLED=1')):script.index('install -m 0755 "$APP_DIR/servercore"')]
        body='set -eu\nfail(){ echo "$*" >&2; exit 1; }\n'+init+reserve+create+dirs+units
        body=body.replace('/opt/',str(self.root)+'/opt/').replace('/var/lib/servercore',str(self.root)+'/var/lib/servercore').replace('/etc/systemd/system',str(self.root)+'/etc/systemd/system')
        body=body.replace('== 0:755','== '+str(os.getuid())+':755').replace('chown servercore:servercore "$STATE_DIR"',':').replace('-o root -g root','')
        body=body.replace('s|'+str(self.root)+'/opt/servercore','s|/opt/servercore').replace('s|'+str(self.root)+'/var/lib/servercore','s|/var/lib/servercore')
        body=body.replace('CREATED_APP=1','CREATED_APP=1\ncp -r systemd "$APP_DIR/"')
        (self.root/'opt').mkdir(exist_ok=True)
        units_dir=self.root/'etc/systemd/system'
        units_dir.mkdir(parents=True,exist_ok=True)
        subprocess.run(['bash','-c',body],check=True,capture_output=True)
        unit=(units_dir/'servercore.service').read_text()
        self.assertIn(str(self.base/'state'),unit)
        self.assertNotIn('StateDirectory=',unit)
        self.assertIn(str(self.base/'app/server.py'),unit)
        marker=(self.base/'app/.servercore-instance').read_text().strip()
        self.assertRegex(marker,r'^[0-9a-f]{16}$')
        return marker

    def test_roundtrip(self):
        other=self.legacy/'other'
        other.write_text('keep')
        for _ in range(2):
            token=self.install_layout()
            backup=self.base/('backups-'+token)/'servercore-main-1234567890123456789'
            backup.mkdir(parents=True)
            (backup/'VERSION').touch()
            (self.base/'state/metrics.sqlite3').touch()
            web='acme-'+token
            (self.base/web/'.well-known/acme-challenge/token').touch()
            upgrade.purge(self.root,lambda *args:None,[],web)
            upgrade.clean_empty_legacy_webroots(self.root)
            self.assertFalse(self.base.exists())
            self.assertEqual(other.read_text(),'keep')

    def test_preserve_shared_then_reinstall(self):
        web='acme-'+self.install_layout()
        ref=self.root/'etc/nginx/site.conf'
        ref.parent.mkdir()
        ref.write_text('root /opt/ServerCore/'+web+';')
        upgrade.purge(self.root,lambda *args:None,[],web)
        self.assertTrue((self.base/web).is_dir())
        self.assertNotEqual(web,'acme-'+self.install_layout())

    def test_empty_legacy_only(self):
        ref=self.root/'etc/letsencrypt/renewal/another.conf'
        ref.parent.mkdir(parents=True)
        ref.write_text('webroot_path = /var/www/servercore-acme,')
        upgrade.clean_empty_legacy_webroots(self.root)
        self.assertTrue(self.legacy.is_dir())
        ref.unlink()
        upgrade.clean_empty_legacy_webroots(self.root)
        self.assertFalse(self.legacy.exists())

    def test_wrong_instance_never_purged(self):
        marker=self.install_layout()
        with self.assertRaises(ValueError):
            upgrade.purge(self.root,lambda *args:None,[],'acme-'+('0'*16 if marker!='0'*16 else '1'*16))
        self.assertTrue((self.base/'state').exists())
