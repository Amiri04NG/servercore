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

APP = admin.APP_DIR if admin.BUNDLED else Path('/opt/servercore')
BACKUPS = APP.parent/('backups-'+admin.INSTANCE) if admin.BUNDLED else Path('/var/backups')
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
    try:
        answer=input('Install this main commit without release signature verification? [Y/n] ')
    except EOFError:
        answer='n'
    if answer != '' and answer.strip().lower() not in ('y','yes'):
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


UNITS = ('servercore.service', 'servercore-admin.socket', 'servercore-admin@.service',
         'servercore-admin-expire.service', 'servercore-admin-expire.timer',
         'servercore-certbot-renew.service', 'servercore-certbot-renew.timer')


def remove_sites(root, run):
    apache = root/'etc/apache2'
    disabled = {}
    sites = ['servercore-panel.conf', 'servercore-acme.conf']
    try:
        for name in sites:
            link = apache/'sites-enabled'/name
            if link.is_symlink():
                if link.resolve() != (apache/'sites-available'/name).resolve():
                    raise ValueError(f'Unexpected site target: {link}')
                disabled[link] = os.readlink(link)
                link.unlink()
            elif link.exists():
                raise ValueError(f'Expected an Apache site link: {link}')
        if disabled:
            run('apache2ctl', 'configtest')
            run('systemctl', 'reload', 'apache2')
    except Exception:
        for link, target in disabled.items():
            if not link.is_symlink():
                link.symlink_to(target)
        raise
    for name in sites:
        (apache/'sites-available'/name).unlink(missing_ok=True)


def remove_panel_rules(run):
    # Match the exact rule emitted by the installer, even with inactive UFW.
    # SSH and HTTP can be shared by other applications.
    rules = run('ufw', 'show', 'added')
    for line in rules.splitlines():
        if re.fullmatch(r"ufw allow [2-5][0-9]{4}/tcp comment 'ServerCore panel'", line.strip()):
            run('ufw', '--force', 'delete', 'allow', line.split()[2], 'comment', 'ServerCore panel')


def clean_empty_legacy_webroots(root=Path('/')):
    # Only rmdir: no glob deletion, no recursion through unknown content.
    refs=[]
    for base in ('etc/apache2','etc/nginx','etc/letsencrypt/renewal'):
        for path in (root/base).rglob('*'):
            if path.is_file() and path.suffix not in ('.pem','.key'):
                refs.append(path.read_text(errors='replace'))
    for name in ('servercore-acme','servercore-v2-acme'):
        web=root/'var/www'/name
        if not web.exists() or web.is_symlink() or web.is_mount():
            continue
        if any('/var/www/'+name in text for text in refs):
            continue
        known=web/'.well-known'
        challenge=known/'acme-challenge'
        if any(p.is_symlink() or p.is_mount() for p in (known,challenge)):
            continue
        for path in (challenge,known,web):
            try:
                path.rmdir()
            except FileNotFoundError:
                continue
            except OSError:
                break


def purge(root, run, domains, webroot):
    bundled=bool(re.fullmatch(r'acme-[a-f0-9]{16}',webroot))
    home=root/'opt/ServerCore'
    if bundled:
        if home.is_symlink() or home.is_mount():
            raise ValueError('Unsafe ServerCore root')
        app,state,web=home/'app',home/'state',home/webroot
        backups=home/('backups-'+webroot[5:])
    elif webroot in ('servercore-acme', 'servercore-v2-acme'):
        state=root/'var/lib/servercore'
        app=root/'opt/servercore'
        web=root/'var/www'/webroot
        backups=root/'var/backups'
    else:
        raise ValueError('Unexpected ACME directory')
    for folder in (state, app, web, root/'etc/servercore', *((backups,) if bundled else ())):
        if folder.is_symlink() or folder.is_mount():
            raise ValueError(f'Unexpected link or mount: {folder}')
    if bundled:
        marker=app/'.servercore-instance'
        if marker.is_symlink() or not marker.is_file() or 'acme-'+marker.read_text().strip()!=webroot:
            raise ValueError('Installation identifier mismatch')
    if root==Path('/'):
        targets=(state,app,web,backups) if bundled else (state,app,web)
        for row in Path('/proc/self/mountinfo').read_text().splitlines():
            if any(row.split()[4].startswith(str(p)+'/') for p in targets):
                raise ValueError('Nested mount in ServerCore files')
    remove_sites(root, run)
    units = root/'etc/systemd/system'
    for name in ('servercore-admin.socket', 'servercore-admin-expire.timer',
                 'servercore-certbot-renew.timer', 'servercore.service'):
        if (units/name).exists():
            run('systemctl', 'disable', '--now', name)
    for name in ('servercore-admin-expire.service', 'servercore-certbot-renew.service'):
        if (units/name).exists():
            run('systemctl', 'stop', name)
    run('systemctl', 'stop', 'servercore-admin@*.service')
    # Preserve resources referenced by other sites or certificate renewals.
    configs = [root/'etc'/service for service in ('apache2', 'nginx')]
    refs = [p.read_text(errors='replace') for d in configs for p in d.rglob('*')
            if p.is_file() and p.suffix not in ('.key', '.pem')]
    for domain in domains:
        name = admin.certificate_name(domain)
        if (root/'etc/letsencrypt/renewal'/(name+'.conf')).is_file():
            if any(name in text for text in refs):
                print('Keeping shared certificate', name)
            else:
                run(admin.CERTBOT, 'delete', '--cert-name', name, '--non-interactive', '--quiet')
    refs.extend(p.read_text(errors='replace') for p in (root/'etc/letsencrypt/renewal').glob('*.conf'))
    web_path = re.compile(re.escape('/'+str(web.relative_to(root))) + r'(?![\w.-])')
    if any(web_path.search(text) for text in refs):
        print('Keeping shared ACME directory', web)
    elif web.exists():
        # Certbot can leave files after an interrupted HTTP-01 challenge.
        # Only remove the configured, dedicated webroot. Never follow links.
        if web.is_symlink() or web.is_mount() or not web.is_dir():
            raise ValueError(f'Unexpected ACME directory: {web}')
        if root == Path('/'):
            prefix = str(web) + '/'
            if any(line.split()[4].startswith(prefix)
                   for line in Path('/proc/self/mountinfo').read_text().splitlines()):
                raise ValueError(f'Mount inside ACME directory: {web}')
        # An unrelated file is not proof of panel ownership. Never recurse
        # through arbitrary contents added after installation.
        known = web/'.well-known'
        challenge = known/'acme-challenge'
        if not known.is_symlink() and not challenge.is_symlink() and challenge.is_dir():
            for child in challenge.iterdir():
                if child.is_file() and not child.is_symlink() and re.fullmatch(r'[A-Za-z0-9_-]+',child.name):
                    child.unlink()
            if not any(challenge.iterdir()):
                challenge.rmdir()
        if not known.is_symlink() and known.is_dir() and not any(known.iterdir()):
            known.rmdir()
        for child in web.iterdir():
            if child.is_symlink():
                child.unlink()
        if any(web.iterdir()):
            print('Preserved unrecognized contents in',web)
        else:
            web.rmdir()
    if (root/'usr/sbin/ufw').exists():
        remove_panel_rules(run)
    else:
        print('UFW unavailable. Skipped firewall cleanup.')
    if any(line.startswith('servercore:') for line in (root/'etc/passwd').read_text().splitlines()):
        run('userdel', 'servercore')
    if any(line.startswith('servercore:') and line.endswith(':') for line in (root/'etc/group').read_text().splitlines()):
        run('groupdel', 'servercore')
    for name in UNITS:
        (units/name).unlink(missing_ok=True)
    run('systemctl', 'daemon-reload')
    for name in ('servercore-admin-expire.timer','servercore-certbot-renew.timer'):
        (root/'var/lib/systemd/timers'/('stamp-'+name)).unlink(missing_ok=True)
    for name in ('run/servercore-smart.json','run/servercore-admin.sock', 'run/servercore-update.status',
                 'etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache',
                 'etc/servercore/release-signers'):
        (root/name).unlink(missing_ok=True)
    keys = root/'etc/servercore'
    if keys.is_dir() and not any(keys.iterdir()):
        keys.rmdir()
    for log in (root/'var/log/apache2').glob('servercore-*.log*'):
        if re.fullmatch(r'servercore-(access|error)\.log(?:\.\d+(?:\.gz)?)?', log.name):
            log.unlink()
    for backup in backups.glob('servercore-*'):
        if (re.fullmatch(r'servercore-(main-)?\d{19}', backup.name) and backup.is_dir()
                and not backup.is_symlink() and not backup.is_mount()):
            if all(p.name in (*MAIN_FILES, 'ServerCore.cli') and p.is_file() for p in backup.iterdir()):
                shutil.rmtree(backup)
            else:
                print('Keeping unrecognized backup contents', backup)
    for folder in (state, app):
        if folder.exists():
            shutil.rmtree(folder)
    if bundled:
        for folder in (backups,home):
            if folder.exists() and not any(folder.iterdir()):
                folder.rmdir()
    for name in ('usr/local/bin/ServerCore', 'usr/local/bin/servercore',
                 'usr/local/sbin/servercore-uninstall', 'run/lock/servercore-admin.lock'):
        (root/name).unlink(missing_ok=True)


def uninstall():
    if os.geteuid() != 0:
        sys.exit('Run as root.')
    print('Permanently remove ServerCore, credentials, history, automatic backups, panel logs,')
    print('services, panel firewall rules, dedicated certificates and the private ACME webroot.')
    print('Shared SSH and HTTP access stays.')
    if input('Type DELETE SERVERCORE to confirm: ') != 'DELETE SERVERCORE':
        print('Cancelled. Nothing removed.')
        return 2

    def run(*args):
        return subprocess.check_output(args, text=True, env=dict(os.environ, LC_ALL='C'))

    with open(admin.LOCK_FILE, 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            data = admin.state()
            domains = admin.known_cert_domains(data, data['current'].get('domain', ''))
        except (OSError, ValueError, TypeError):
            print('Cannot identify owned certificates. Keeping certificate files.')
            domains = []
        allowed=({APP.parent/('acme-'+admin.INSTANCE)} if admin.BUNDLED else
                 {Path('/var/www/servercore-acme'),Path('/var/www/servercore-v2-acme')})
        if admin.WEB not in allowed:
            raise ValueError('Unknown ACME webroot')
        if admin.legacy_timer() and not admin.independent_renewal():
            own = {admin.certificate_name(x) for x in domains}
            if any(p.stem not in own for p in Path('/etc/letsencrypt/renewal').glob('*.conf')):
                print('Other certificates use this host. No independent active and enabled Certbot timer detected.')
                if input('Confirm another renewal schedule is working by typing RENEWAL VERIFIED: ') != 'RENEWAL VERIFIED':
                    return 2
        purge(Path('/'), run, domains, admin.WEB.name)
        try:
            clean_empty_legacy_webroots()
        except OSError:
            print('Legacy ACME cleanup skipped.')
    print('ServerCore removed.')
    return 0


if __name__=='__main__':
    if sys.argv[1:] == ['--uninstall']:
        try:
            sys.exit(uninstall())
        except Exception as error:
            sys.exit(f'Removal incomplete: {error}')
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
