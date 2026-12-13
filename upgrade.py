"""One-shot update worker. Signed releases plus an explicit local terminal main channel."""
import fcntl
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import admin
from monitor import newer

APP = Path('/opt/servercore')
BACKUPS = Path('/var/backups')
SIGNERS = Path('/etc/servercore/release-signers')
STATUS = Path('/run/servercore-update.status')
REMOTE = 'https://github.com/Amiri04NG/servercore.git'
FILES = ('dashboard.html','login.html','index.html','monitor.py','features.py',
         'server.py','admin.py','upgrade.py','VERSION')


def validate(tag):
    if not isinstance(tag,str) or not re.fullmatch(r'v?\d{1,5}\.\d{1,5}\.\d{1,5}',tag):
        raise ValueError('Invalid release')
    if not newer(tag,(APP/'VERSION').read_text().strip()):
        raise ValueError('Release is not newer')
    for path in (SIGNERS.parent,SIGNERS):
        if not path.exists() or path.is_symlink() or path.stat().st_uid or path.stat().st_mode & 0o022:
            raise ValueError('A root-owned trusted signing key is required')
    if not SIGNERS.is_file():
        raise ValueError('Missing trusted signer')


def status(text):
    STATUS.write_text(text)
    STATUS.chmod(0o644)


def stage(tag,folder):
    def git(*args):
        return subprocess.check_output(['/usr/bin/git',*args],cwd=folder,
            env={'PATH':'/usr/bin:/bin','GIT_TERMINAL_PROMPT':'0','LC_ALL':'C'},
            text=True,timeout=100)
    git('init','-q')
    ref = 'refs/tags/'+tag
    git('fetch','--depth=1','--no-tags',REMOTE,ref+':'+ref)
    obj = git('cat-file','tag',ref)
    if not obj.startswith('object ') or obj.splitlines()[1:3]!=['type commit','tag '+tag] or '\n-----BEGIN SSH SIGNATURE-----' not in obj:
        raise ValueError('Expected signed SSH release')
    # Verify the exact tag payload, including its embedded name and object ID.
    raw = subprocess.check_output(['/usr/bin/git','cat-file','tag',ref],cwd=folder,timeout=10)
    payload,sep,signature = raw.rpartition(b'-----BEGIN SSH SIGNATURE-----')
    if not sep or not payload.endswith(b'\n'):
        raise ValueError('Malformed release signature')
    with tempfile.NamedTemporaryFile() as f:
        f.write(sep+signature)
        f.flush()
        subprocess.run(['/usr/bin/ssh-keygen','-Y','verify','-I','servercore',
                        '-n','git','-f',str(SIGNERS),'-s',f.name],
                       input=payload,timeout=10,check=True)
    git('checkout','-q','--detach',ref)
    for name in FILES:
        if not stat.S_ISREG((folder/name).lstat().st_mode):
            raise ValueError('Invalid release file')
    if (folder/'VERSION').read_text().strip()!=tag.lstrip('v'):
        raise ValueError('Version mismatch')
    for name in FILES:
        if name.endswith('.py'):
            compile((folder/name).read_bytes(),name,'exec')


def deploy(source):
    for name in FILES:
        with tempfile.NamedTemporaryFile(dir=APP,delete=False) as f:
            f.write((source/name).read_bytes())
            os.fchmod(f.fileno(),0o644)
        os.replace(f.name,APP/name)


def restart():
    admin.run(admin.SYSTEMCTL,'restart','servercore.service')
    admin.check(admin.valid(admin.state()['current']))


def main(tag):
    validate(tag)
    status('Verifying '+tag)
    with tempfile.TemporaryDirectory() as work:
        source = Path(work)
        stage(tag,source)
        backup = BACKUPS/('servercore-'+str(time.time_ns()))
        backup.mkdir(mode=0o700,parents=True)
        for name in FILES:
            shutil.copyfile(APP/name,backup/name)
        try:
            status('Installing '+tag)
            deploy(source)
            restart()
        except Exception:
            status('Rolling back')
            deploy(backup)
            restart()
            status('Rolled back')
            return 1
        status('Installed '+tag)
        return 0


MENU = Path('/usr/local/bin/ServerCore')
APPLIED = 'refs/servercore/applied'
MAIN_FILES = FILES + ('servercore',)


def git(*args):
    return subprocess.check_output(['/usr/bin/git', *args], cwd=APP, timeout=120,
        env={'PATH':'/usr/bin:/bin', 'GIT_TERMINAL_PROMPT':'0', 'LC_ALL':'C'})


def replace_file(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fchmod(tmp.fileno(),mode)
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp.name,path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def branch_update():
    """Root terminal only. Keep the installation's local configuration out of Git."""
    print('Checking GitHub main...',flush=True)
    git('fetch','--no-tags',REMOTE,'refs/heads/main')
    target=git('rev-parse','--verify','FETCH_HEAD^{commit}').decode().strip()
    previous=git('for-each-ref','--format=%(objectname)',APPLIED).decode().strip()
    base=previous or git('rev-parse','HEAD').decode().strip()
    if base!=target:
        git('merge-base','--is-ancestor',base,target)
    if base==target:
        print('Already up to date · '+target[:12])
        return 0
    updates={}
    for name in MAIN_FILES:
        entry=git('ls-tree',target,'--',name)
        if not entry.startswith((b'100644 blob ',b'100755 blob ')):
            raise ValueError('Missing or invalid file: '+name)
        old=git('show',base+':'+name)
        data=git('show',target+':'+name)
        if old==data:
            continue
        if name.endswith('.py'):
            compile(data,name,'exec')
        elif name=='servercore':
            subprocess.run(['/bin/bash','-n'],input=data,check=True)
        for dest in ([APP/name,MENU] if name=='servercore' else [APP/name]):
            if not stat.S_ISREG(dest.lstat().st_mode):
                raise ValueError('Unexpected path: '+str(dest))
            current=dest.read_bytes()
            # Preserve the dedicated ACME directory on shared-host installations.
            if name=='admin.py' and current==old.replace(b'/var/www/servercore-acme',b'/var/www/servercore-v2-acme'):
                data=data.replace(b'/var/www/servercore-acme',b'/var/www/servercore-v2-acme')
            elif current not in (old,data):
                raise ValueError('Local edits detected, keeping '+str(dest))
            if current!=data:
                updates[dest]=data
    print('GitHub main: '+base[:12]+' -> '+target[:12])
    if not updates:
        git('update-ref',APPLIED,target,previous or '0'*40)
        print('Panel files already current.')
        return 0
    print('Changed files: '+', '.join(sorted({p.name for p in updates})))
    if input('Install this main commit without release signature verification? [y/N] ').strip().lower() not in ('y','yes'):
        print('Cancelled.')
        return 0
    if admin.state().get('pending'):
        raise ValueError('Confirm pending panel settings first')
    backup=BACKUPS/('servercore-main-'+str(time.time_ns()))
    backup.mkdir(mode=0o700,parents=True)
    print('Backup: '+str(backup),flush=True)
    copies={}
    for path in updates:
        saved=backup/('ServerCore.cli' if path==MENU else path.name)
        shutil.copy2(path,saved)
        copies[path]=saved
    try:
        for path,data in updates.items():
            replace_file(path,data,0o755 if path in (MENU,APP/'servercore') else 0o644)
        restart()
        git('update-ref',APPLIED,target,previous or '0'*40)
    except BaseException:
        print('Update failed. Restoring previous files...',flush=True)
        for path,saved in copies.items():
            replace_file(path,saved.read_bytes(),stat.S_IMODE(saved.stat().st_mode))
        restart()
        print('Restored and verified previous panel.')
        raise
    print('Update successful · '+target[:12]+' · HTTPS OK')
    return 0


if __name__=='__main__':
    try:
        with open(admin.LOCK_FILE,'a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if sys.argv[1:]==['--main']:
                try:
                    sys.exit(branch_update())
                except Exception as error:
                    print('Update stopped:',error,file=sys.stderr)
                    sys.exit(1)
            sys.exit(main(sys.argv[1]))
    except Exception:
        status('Failed · see servercore-update journal')
        raise
