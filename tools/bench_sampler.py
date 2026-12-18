"""Measure incremental collector cost on this host. Does not launch a server."""
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import monitor

def bench():
    sampler=monitor.Hardware()
    changes=monitor.Deviations()
    timings=[]
    rows=[]
    for i in range(301):
        t=time.process_time_ns()
        h=sampler.sample()
        row=dict(t=i*2,cpu=20,ram=50,disk=60,disk_used=24,hardware=h)
        changes.update(row)
        if i:
            timings.append((time.process_time_ns()-t)/1e6)
        rows.append(row)
    with tempfile.TemporaryDirectory() as tmp:
        db=monitor.Store(Path(tmp)/'test.sqlite')
        for i in range(0,300,30):
            db.record(rows[i:i+30])
        print(json.dumps(dict(samples=len(timings),median_ms=statistics.median(timings),
            p95_ms=sorted(timings)[284],hardware_bytes=len(json.dumps(h).encode()),
            cores=len(h['cores']),interfaces=len(h['net']),disks=len(h['devices']))))
if __name__=='__main__':
    bench()
