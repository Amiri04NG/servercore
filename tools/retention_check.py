"""Accelerated SQLite replay only. Never opens a real panel database."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import monitor


def replay(days):
    start=1704067200
    count=days*1440
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'test.sqlite3'
        store=monitor.Store(path)
        fixture=dict(net=[dict(name='test0',transfer=[512,256,2],rx=256,tx=128)],
                     devices=[dict(name='test1',elapsed=2,ops=2,latency=1,read=2048,write=512)])
        before=time.monotonic()
        for i in range(count):
            if i%1440==0:
                store=monitor.Store(path)
            batch=[dict(t=start+i*60+j*2,cpu=j,ram=50,disk=30,disk_used=24,hardware=fixture)
                   for j in range(30)]
            store.record(batch)
            if i%60==0:
                store.record(batch)
        end=start+count*60-2
        expected=min(count,30*1440)*30
        result=store.explore('cpu','',720,end)
        traffic=store.traffic('test0',720,end)
        assert result['samples']==expected and result['stats']['mean']==14.5
        assert traffic['rx']==512*expected and traffic['tx']==256*expected
        assert store.footprint()['oldest']>=end-30*monitor.DAY-60
        with store.db() as db:
            assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        print(json.dumps(dict(simulated_days=days,input_samples=count*30,reported_samples=expected,
                              seconds=round(time.monotonic()-before,2),**store.footprint())))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--days',type=int,choices=range(1,33),default=31)
    replay(parser.parse_args().days)
