"""Measure isolated idle containers on a disposable Linux Docker host (cgroup v2)."""
import json
import secrets
import subprocess
import tempfile
import time
from pathlib import Path


def call(*args):
    return subprocess.check_output(args, text=True).strip()


def sample(cid, port):
    pid = int(call('docker', 'inspect', '-f', '{{.State.Pid}}', cid))
    proc = Path('/proc', str(pid))
    listeners = [line.split() for name in ('tcp','tcp6')
                 for line in (proc/'net'/name).read_text().splitlines()[1:]]
    if not any(row[3]=='0A' and int(row[1].split(':')[1],16)==port for row in listeners):
        raise RuntimeError('No listener')
    path = Path('/sys/fs/cgroup') / (proc/'cgroup').read_text().strip().split('0::')[1].lstrip('/')
    stats = dict(line.split() for line in (path/'cpu.stat').read_text().splitlines())
    mem = dict(line.split() for line in (path/'memory.stat').read_text().splitlines())
    return time.monotonic(), int(stats['usage_usec']), (int((path/'memory.current').read_text())-int(mem['inactive_file']))/2**20


def bench(name, image, port, opts, *command):
    call('docker','pull',image)
    digest = call('docker','image','inspect','-f','{{index .RepoDigests 0}}',image)
    cid = call('docker','run','-d','--network=none','--memory=1g','--cpus=2',
               '--pids-limit=512','--security-opt=no-new-privileges',*opts,digest,*command)
    try:
        for _ in range(30):
            time.sleep(2)
            try:
                sample(cid,port)
                break
            except RuntimeError:
                continue
        else:
            raise RuntimeError(name+' did not start')
        time.sleep(15)
        start, cpu, _ = sample(cid,port)
        values = []
        for _ in range(30):
            time.sleep(2)
            end, used, memory = sample(cid,port)
            values.append(memory)
        print('RESULT',json.dumps(dict(name=name,image=digest,seconds=round(end-start,2),
              cpu_one_core_pct=round((used-cpu)/(end-start)/10000,3),
              mean_mib=round(sum(values)/len(values),2),peak_mib=round(max(values),2))),flush=True)
    finally:
        call('docker','rm','-f','-v',cid)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for file in ('server.py','monitor.py','features.py','VERSION','dashboard.html','index.html','login.html'):
            (root/file).write_bytes(Path(file).read_bytes())
        (root/'password-v2.json').write_text(json.dumps(dict(salt=secrets.token_hex(16),hash=secrets.token_hex(32))))
        call('ssh-keygen','-q','-t','ed25519','-N','','-f',str(root/'key'))
        key = (root/'key.pub').read_text().strip()
        (root/'key').unlink()
        targets = [
            ('ServerCore','python:3.12-slim',8765,['-v',tmp+':/app:ro','-w','/app','-e','SERVERCORE_STATE_DIR=/tmp'],
             'sh','-ec','cp password-v2.json /tmp/ && exec python -B server.py'),
            ('Beszel agent only','henrygd/beszel-agent:latest',45876,['-e','KEY='+key,'-e','LISTEN=45876']),
            ('Glances web','nicolargo/glances:latest-full',61208,['-e','GLANCES_OPT=-w']),
            ('Netdata','netdata/netdata:stable',19999,['-e','DO_NOT_TRACK=1'])]
        failed = []
        for target in targets:
            try:
                bench(*target)
            except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError) as err:
                failed.append(target[0])
                print(target[0],err,flush=True)
        if failed:
            raise SystemExit('Incomplete benchmark: '+', '.join(failed))


if __name__ == '__main__':
    main()
