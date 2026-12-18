import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import upgrade


class MenuUpdate(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        repo=root/'repo'
        repo.mkdir()
        self.app=root/'app'
        self.menu=root/'ServerCore'
        def git(*args):
            subprocess.run(['/usr/bin/git',*args],cwd=repo,check=True)
        git('init','-q','-b','main')
        git('config','user.name','Local test')
        git('config','user.email','local@example.invalid')
        for name in upgrade.MAIN_FILES:
            (repo/name).write_text('# original\n')
        (repo/'admin.py').write_text('WEB="/var/www/servercore-acme"\n')
        git('add','.')
        git('commit','-qm','Initial')
        git('clone','-q',str(repo),str(self.app))
        self.menu.write_text('# original\n')
        (self.app/'admin.py').write_text('WEB="/var/www/servercore-v2-acme"\n')
        for name in ('admin.py','server.py','servercore'):
            with (repo/name).open('a') as f:
                f.write('# updated\n')
        git('commit','-qam','Next')
        for key,value in dict(APP=self.app,REMOTE=str(repo),MENU=self.menu).items():
            ctx=patch.object(upgrade,key,value)
            ctx.start()
            self.addCleanup(ctx.stop)
        ctx=patch.object(upgrade.admin,'state',return_value={})
        ctx.start()
        self.addCleanup(ctx.stop)

    def tearDown(self):
        self.assertEqual({p.name for p in self.app.parent.iterdir()}, {'repo','app','ServerCore'})

    def test_apply_and_repeat(self):
        with patch('builtins.input',return_value='y'),patch.object(upgrade,'restart') as restart:
            self.assertEqual(upgrade.branch_update(),0)
            self.assertEqual(upgrade.branch_update(),0)
            restart.assert_called_once()
        self.assertIn('updated',self.menu.read_text())
        self.assertEqual((self.app/'admin.py').read_text(),'WEB="/var/www/servercore-v2-acme"\n# updated\n')

    def test_enter_installs_main(self):
        with patch('builtins.input',return_value='') as prompt, patch.object(upgrade,'restart') as restart:
            self.assertEqual(upgrade.branch_update(),0)
            self.assertIn('[Y/n]',prompt.call_args.args[0])
            restart.assert_called_once()
        self.assertIn('updated',self.menu.read_text())

    def test_invalid_or_closed_input_cancels(self):
        with patch('builtins.input',side_effect=['N','no','maybe',' ',EOFError()]), patch.object(upgrade,'restart') as restart:
            for _ in range(5):
                self.assertEqual(upgrade.branch_update(),0)
            restart.assert_not_called()
        self.assertEqual(self.menu.read_text(),'# original\n')

    def test_decline_and_local_conflict(self):
        with patch('builtins.input',return_value='n'):
            self.assertEqual(upgrade.branch_update(),0)
        self.assertEqual(self.menu.read_text(),'# original\n')
        (self.app/'server.py').write_text('# custom')
        with self.assertRaisesRegex(ValueError,'Local edits'):
            upgrade.branch_update()
        self.assertEqual((self.app/'server.py').read_text(),'# custom')

    def test_health_failure(self):
        with patch('builtins.input',return_value='y'),patch.object(upgrade,'restart',side_effect=[RuntimeError(),None]):
            with self.assertRaises(RuntimeError):
                upgrade.branch_update()
        self.assertEqual(self.menu.read_text(),'# original\n')
        self.assertEqual((self.app/'server.py').read_text(),'# original\n')
        self.assertEqual(upgrade.git('for-each-ref',upgrade.APPLIED),b'')
