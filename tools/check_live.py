"""Read-only live sampler comparison. Isolated storage, no HTTP server or outbound requests."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import resource
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def reference():
    with open('/proc/stat') as f:
        counters=list(map(int,f.readline().split()[1:9]))
    mem={row.split(':')[0]:int(row.split()[1]) for row in Path('/proc/meminfo').read_text().splitlines()}
    return sum(counters),sum(counters[3:5]),100*(1-mem['MemAvailable']/mem['MemTotal'])


def p95(values):
    return round(sorted(values)[math.ceil(len(values)*.95)-1],4) if values else None


def run(count):
    with tempfile.TemporaryDirectory() as tmp:
        salt=os.urandom(16)
        digest=hashlib.sha256(os.urandom(32)).hexdigest()
        Path(tmp,'password-v2.json').write_text(json.dumps(dict(salt=salt.hex(),hash=digest)))
        with patch.dict(os.environ,SERVERCORE_STATE_DIR=tmp),patch('socket.getaddrinfo',side_effect=OSError):
            import server
        cpu_errors,ram_errors,durations=[],[],[]
        server.sample()
        total,idle,_=reference()
        start=time.monotonic()
        initial=time.process_time()
        for i in range(1,count+1):
            time.sleep(max(0,start+i*2-time.monotonic()))
            new,idle_new,ram=reference()
            tick=time.monotonic()
            last=server.current.get('t')
            server.sample()
            durations.append((time.monotonic()-tick)*1000)
            if new>total and server.current.get('t')!=last:
                cpu=100*(1-(idle_new-idle)/(new-total))
                cpu_errors.append(abs(server.current['cpu']-cpu))
                ram_errors.append(abs(server.current['ram']-ram))
            total,idle=new,idle_new
            if i%30==0:
                print(json.dumps(dict(samples=i,valid=len(cpu_errors),elapsed=round(time.monotonic()-start),peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)),file=sys.stderr,flush=True)
        server.v2.flush()
        elapsed=time.monotonic()-start
        result=dict(requested=count,valid=len(cpu_errors),seconds=round(elapsed,2),
                    cpu_error_pp_p95=p95(cpu_errors),ram_error_pp_p95=p95(ram_errors),
                    sample_ms_p95=p95(durations),process_cpu_pct=round(100*(time.process_time()-initial)/elapsed,3),
                    peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        print(json.dumps(result))
        if len(cpu_errors)<count*.99 or max(p95(cpu_errors),p95(ram_errors))>2:
            raise SystemExit('Outside live sampling targets')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--samples',type=int,default=1800)
    args=parser.parse_args()
    if args.samples<1:
        parser.error('Positive sample count required')
    run(args.samples)
