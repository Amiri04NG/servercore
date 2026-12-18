"""Persistent metrics, alert policy and bounded, read-only host inspection."""
import collections
import contextlib
import datetime
import email.utils
import functools
import heapq
import ipaddress
import json
import os
import re
import sqlite3
import stat
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

DAY = 86400
G = 1024**3
DEFAULTS = dict(cpu=True, ram=True, disk=True, ssl=True, reboot=True,
                login=False, logout=False, failed=False, update=True, recovery=True,
                anomaly=False, daily=False, hour='08:00', cpu_limit=80, ram_limit=80,
                disk_limit=80, country='', ttl=30, panel_link=False)


def preferences(data):
    result = {}
    for key, default in DEFAULTS.items():
        # Existing installations inherit the sign-in preference until saved.
        value = data.get(key, data.get('login', False) if key=='logout' else default)
        if type(value) is not type(default):
            raise ValueError('Invalid setting')
        if key.endswith('_limit') and not 10 <= value <= 100:
            raise ValueError('Threshold must be 10–100')
        result[key] = value
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', result['hour']):
        raise ValueError('Invalid report time')
    if result['ttl'] not in (15, 30, 60, 120, 240):
        raise ValueError('Invalid session lifetime')
    if not re.fullmatch('[A-Z]{2}|', result['country']):
        raise ValueError('Invalid country')
    return result


@functools.lru_cache(maxsize=256)
def country(ip):
    try:
        if ipaddress.ip_address(ip).is_global:
            out = subprocess.check_output(['/usr/bin/geoiplookup', ip], timeout=2, text=True)
            match = re.search(r'Country Edition: ([A-Z]{2}),', out)
            if match:
                return match[1]
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return ''


class Store:
    # Active SQLite pages, excluding free pages available for reuse and the WAL.
    history_budget=256*1024**2
    history_tables=('checkpoints','telemetry','samples','traffic','disk_latency')

    @staticmethod
    def occupied(db):
        pages=db.execute('PRAGMA page_count').fetchone()[0]
        unused=db.execute('PRAGMA freelist_count').fetchone()[0]
        return (pages-unused)*db.execute('PRAGMA page_size').fetchone()[0]

    def footprint(self):
        with self.db() as db:
            oldest=db.execute('SELECT min(t) FROM samples').fetchone()[0]
            return dict(bytes=self.occupied(db),budget=self.history_budget,oldest=oldest)

    def retain(self,db,t):
        for table in (*self.history_tables,'events'):
            db.execute(f'DELETE FROM {table} WHERE t<?',(t-30*DAY,))
        if self.occupied(db)<=self.history_budget:
            return
        # Bounded batches. Do not lock out other writers during a large upgrade.
        for _ in range(4):
            first=db.execute('SELECT min(t) FROM samples').fetchone()[0]
            if first is None or first>=t:
                break
            for table in self.history_tables:
                db.execute(f'DELETE FROM {table} WHERE t<?',(min(t,first+3600),))
            if self.occupied(db)<=self.history_budget*.95:
                break

    def __init__(self, path):
        self.path = path
        with self.db() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS checkpoints(t INTEGER PRIMARY KEY,stamp REAL);
            CREATE TABLE IF NOT EXISTS samples(
              t INTEGER PRIMARY KEY,n INTEGER,cpu REAL,ram REAL,disk REAL,
              cmin REAL,cmax REAL,rmin REAL,rmax REAL,dmin REAL,dmax REAL,used REAL);
            CREATE TABLE IF NOT EXISTS telemetry(
              metric TEXT,dev TEXT,t INTEGER,avg REAL,low REAL,high REAL,n INTEGER,
              PRIMARY KEY(metric,dev,t)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS telemetry_time ON telemetry(t);
            CREATE TABLE IF NOT EXISTS disk_latency(
              dev TEXT,t INTEGER,elapsed INTEGER,ops INTEGER,low REAL,high REAL,n INTEGER,
              PRIMARY KEY(dev,t)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS disk_latency_time ON disk_latency(t);
            CREATE TABLE IF NOT EXISTS traffic(
              dev TEXT,t INTEGER,rx INTEGER,tx INTEGER,seconds REAL,PRIMARY KEY(dev,t)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS traffic_time ON traffic(t);
            CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT);
            CREATE TABLE IF NOT EXISTS events(t INTEGER,kind TEXT,info TEXT);
            CREATE TABLE IF NOT EXISTS event_source(id INTEGER PRIMARY KEY,source TEXT);
            CREATE TRIGGER IF NOT EXISTS forget_source AFTER DELETE ON events BEGIN
              DELETE FROM event_source WHERE id=old.rowid;
            END;
            CREATE TABLE IF NOT EXISTS read_events(id INTEGER PRIMARY KEY);
            CREATE TRIGGER IF NOT EXISTS forget_read AFTER DELETE ON events BEGIN
              DELETE FROM read_events WHERE id=old.rowid;
            END;
            """)

    @contextlib.contextmanager
    def db(self):
        with contextlib.closing(sqlite3.connect(self.path,timeout=4)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def get(self, key, fallback=None):
        with self.db() as db:
            row = db.execute('SELECT v FROM kv WHERE k=?',(key,)).fetchone()
            return json.loads(row[0]) if row else fallback

    def put(self, key, value):
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO kv VALUES(?,?)',(key,json.dumps(value)))

    def record(self, batch):
        """Merge persisted minutes, accepting retries of a chronological batch."""
        if not batch:
            return
        t = int(batch[-1]['t'])//60*60
        if any(int(r['t'])//60*60!=t for r in batch):
            raise ValueError('One minute per batch required')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            last=db.execute('SELECT stamp FROM checkpoints WHERE t=?',(t,)).fetchone()
            fresh=[r for r in batch if not last or r['t']>last[0]]
            if not fresh:
                return
            values = [[s[k] for s in fresh] for k in ('cpu','ram','disk')]
            row = [t,len(fresh),*(sum(a)/len(a) for a in values),
                   *(v for a in values for v in (min(a),max(a))),fresh[-1]['disk_used']]
            db.execute("""INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(t) DO UPDATE SET
                cpu=(cpu*n+excluded.cpu*excluded.n)/(n+excluded.n),
                ram=(ram*n+excluded.ram*excluded.n)/(n+excluded.n),
                disk=(disk*n+excluded.disk*excluded.n)/(n+excluded.n),
                cmin=min(cmin,excluded.cmin), cmax=max(cmax,excluded.cmax),
                rmin=min(rmin,excluded.rmin), rmax=max(rmax,excluded.rmax),
                dmin=min(dmin,excluded.dmin), dmax=max(dmax,excluded.dmax),
                used=excluded.used,n=n+excluded.n""",row)
            extras=collections.defaultdict(list)
            for sample in fresh:
                for key,val in extra_metrics(sample).items():
                    extras[key].append(val)
            db.executemany("""INSERT INTO telemetry VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(metric,dev,t) DO UPDATE SET
                avg=(avg*n+excluded.avg*excluded.n)/(n+excluded.n),
                low=min(low,excluded.low),high=max(high,excluded.high),n=n+excluded.n""",
                ((k,dev,t,sum(vals)/len(vals),min(vals),max(vals),len(vals))
                 for (k,dev),vals in extras.items()))
            latency=collections.defaultdict(list)
            for sample in fresh:
                for drive in (sample.get('hardware') or {}).get('devices',[])[:16]:
                    if drive.get('ops',0)>0 and drive.get('elapsed') is not None:
                        latency[drive['name']].append((drive['elapsed'],drive['ops']))
            for dev,items in latency.items():
                values=[ms/ops for ms,ops in items]
                db.execute("""INSERT INTO disk_latency VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(dev,t) DO UPDATE SET elapsed=elapsed+excluded.elapsed,
                    ops=ops+excluded.ops, low=min(low,excluded.low),high=max(high,excluded.high),
                    n=n+excluded.n""",(dev,t,sum(ms for ms,_ in items),sum(n for _,n in items),
                                       min(values),max(values),len(items)))
            totals=collections.defaultdict(lambda:[0,0,0.0])
            for sample in fresh:
                for nic in (sample.get('hardware') or {}).get('net',[])[:16]:
                    delta=nic.get('transfer')
                    if delta:
                        volume=totals[nic['name']]
                        for i,value in enumerate(delta):
                            volume[i]+=value
            db.executemany("""INSERT INTO traffic VALUES(?,?,?,?,?)
                ON CONFLICT(dev,t) DO UPDATE SET rx=rx+excluded.rx, tx=tx+excluded.tx,
                seconds=seconds+excluded.seconds""",
                ((name,t,*volume) for name,volume in totals.items()))
            db.execute('INSERT OR REPLACE INTO checkpoints VALUES(?,?)',(t,fresh[-1]['t']))
            if not last:
                self.retain(db,t)

    def history(self, hours, now=None):
        if hours not in (1,6,24,168,720):
            raise ValueError('Invalid range')
        start = int(now or time.time())-hours*3600
        step = max(60,hours*3600//240)
        with self.db() as db:
            rows = db.execute("""SELECT min(t) t,sum(cpu*n)/sum(n) cpu,
                sum(ram*n)/sum(n) ram,sum(disk*n)/sum(n) disk
                FROM samples WHERE t>=? GROUP BY t/? ORDER BY t""",(start,step))
            points = list(map(dict,rows))
            stats = {}
            for k in ('cpu','ram','disk'):
                stats[k] = list(db.execute(f"""SELECT min({k[0]}min),
                    sum({k}*n)/sum(n),max({k[0]}max)
                    FROM samples WHERE t>=?""",(start,)).fetchone())
            return dict(points=points,stats=stats)

    def explore(self, metric, device, hours, now=None):
        if hours not in (1,6,24,168,720) or len(device)>64:
            raise ValueError('Invalid range or device')
        end = int(now or time.time())//60*60
        start = end-hours*3600+60
        step = max(60,hours*3600//180)
        if metric in ('cpu','ram','disk'):
            sql = f'SELECT t,{metric} AS v,{metric[0]}min,{metric[0]}max,n,n AS samples FROM samples WHERE t BETWEEN ? AND ?'
            params = ()
        elif metric=='op_latency':
            sql='SELECT t,elapsed*1.0/ops AS v,low,high,ops AS n,n AS samples FROM disk_latency WHERE dev=? AND t BETWEEN ? AND ?'
            params=(device,)
        elif metric in ('rx','tx','read','write','iops','latency','busy','load','memory','io','cpu_wait','steal','iowait'):
            sql = 'SELECT t,avg AS v,low,high,n,n AS samples FROM telemetry WHERE metric=? AND dev=? AND t BETWEEN ? AND ?'
            params = (metric,device)
        else:
            raise ValueError('Unknown metric')
        with self.db() as db:
            rows = db.execute(sql+' ORDER BY t',(*params,start,end)).fetchall()
            previous = previous_samples = None
            if hours<720:
                previous,previous_samples = db.execute('SELECT sum(v*n)/sum(n),coalesce(sum(samples),0) FROM ('+sql+')',
                                      (*params,start-hours*3600,start-60)).fetchone()
        groups = {}
        for ts,v,lo,hi,n,_ in rows:
            bucket = start+(ts-start)//step*step
            g=groups.setdefault(bucket,[0,0,lo,hi])
            g[0]+=v*n
            g[1]+=n
            g[2]=min(g[2],lo)
            g[3]=max(g[3],hi)
        data = [[ts,round(s/n,4),lo,hi] for ts,(s,n,lo,hi) in groups.items()]
        stats = {}
        if rows:
            ordered=sorted(r[1] for r in rows)
            stats=dict(low=min(r[2] for r in rows),high=max(r[3] for r in rows),
                       mean=sum(r[1]*r[4] for r in rows)/sum(r[4] for r in rows),
                       p95=ordered[(95*len(rows)-1)//100],previous=previous,
                       peak_time=max(rows,key=lambda r:r[3])[0])
        return dict(points=data,stats=stats,start=start,end=end,step=step,minutes=len(rows),
                    samples=sum(r[5] for r in rows),expected=hours*1800,
                    previous_samples=previous_samples,partial=sum(r[5]<30 for r in rows),
                    operations=sum(r[4] for r in rows) if metric=='op_latency' else None)

    def traffic(self, device, hours, now=None):
        if not device or len(device)>64 or hours not in (1,6,24,168,720):
            raise ValueError('Invalid interface or interval')
        end=int(now or time.time())//60*60
        start=end-hours*3600+60
        with self.db() as db:
            row=db.execute("""SELECT sum(rx),sum(tx),sum(seconds),count(*)
                FROM traffic WHERE dev=? AND t BETWEEN ? AND ?""",(device,start,end)).fetchone()
        return dict(rx=row[0],tx=row[1],seconds=row[2],minutes=row[3],hours=hours)

    def forecast(self, free):
        with self.db() as db:
            rows = db.execute("""SELECT avg(t),avg(used) FROM samples WHERE t>=?
                    GROUP BY t/3600 ORDER BY t""",(time.time()-7*DAY,)).fetchall()
        span=(rows[-1][0]-rows[0][0])/3600 if rows else 0
        meta=dict(hours=len(rows),span=round(span,1),fit=None)
        if len(rows)<24 or span<24:
            return dict(growth=None, days=None,**meta)
        xs = [(r[0]-rows[0][0])/DAY for r in rows]
        mean = sum(xs)/len(xs)
        rate = sum((x-mean)*r[1] for x,r in zip(xs,rows))/sum((x-mean)**2 for x in xs)
        avg=sum(r[1] for r in rows)/len(rows)
        variance=sum((r[1]-avg)**2 for r in rows)
        residual=sum((r[1]-avg-rate*(x-mean))**2 for x,r in zip(xs,rows))
        fit=max(0,1-residual/variance) if variance else 0
        # Avoid extrapolating noisy, sparse or stale observations.
        reliable=fit>=.6 and len(rows)>=(span+1)*.6 and time.time()-rows[-1][0]<7200
        meta.update(fit=round(fit,3),reliable=reliable)
        return dict(growth=rate,days=free/rate if reliable and rate>0.001 else None,**meta)

    def event(self, kind, info, source=None):
        with self.db() as db:
            inserted=db.execute('INSERT INTO events VALUES(?,?,?)',(int(time.time()),kind,info))
            if source:
                db.execute('INSERT INTO event_source VALUES(?,?)',(inserted.lastrowid,source))
            db.execute('DELETE FROM events WHERE rowid <= (SELECT max(rowid) FROM events)-2000')

    def unread(self):
        with self.db() as db:
            return db.execute("""SELECT count(*) FROM events WHERE kind NOT IN ('login','logout','failed')
                                AND rowid NOT IN (SELECT id FROM read_events)""").fetchone()[0]

    def read_through(self,boundary):
        if type(boundary) is not int or not 0<=boundary<2**63:
            raise ValueError('Invalid notification snapshot')
        with self.db() as db:
            db.execute("""INSERT OR IGNORE INTO read_events SELECT rowid FROM events
                          WHERE rowid<=? AND kind NOT IN ('login','logout','failed')""",(boundary,))
        return dict(unread=self.unread())

    def event_page(self, security=False, page=0, snapshot=None):
        # Page zero is the compact view. Pin expanded pages to the same
        # insertion boundary so newly arriving events don't repeat older rows.
        op = 'IN' if security else 'NOT IN'
        where = f"kind {op} ('login','logout','failed') AND rowid<=?"
        size = 25 if page else 10
        with self.db() as db:
            db.execute('BEGIN')
            latest = db.execute('SELECT coalesce(max(rowid),0) FROM events').fetchone()[0]
            boundary = min(snapshot,latest) if snapshot is not None else latest
            count = db.execute('SELECT count(*) FROM events WHERE '+where,(boundary,)).fetchone()[0]
            pages = max(1,(count+24)//25)
            page = min(page,pages) if count>10 else 0
            offset = max(0,page-1)*size
            unread=0 if security else db.execute('SELECT count(*) FROM events WHERE '+where+
                      ' AND rowid NOT IN (SELECT id FROM read_events)',(boundary,)).fetchone()[0]
            rows = db.execute('SELECT t,kind,info,(SELECT source FROM event_source WHERE id=events.rowid) AS source,rowid AS id,rowid IN (SELECT id FROM read_events) AS seen FROM events WHERE '+where+
                              ' ORDER BY t DESC,rowid DESC LIMIT ? OFFSET ?',
                              (boundary,size,offset))
            return dict(events=list(map(dict,rows)),total=count,page=page,pages=pages,
                        snapshot=boundary,offset=offset,unread=unread)

    def events(self, security=False):
        return self.event_page(security)['events']


class Processes:
    def __init__(self):
        self.last = {}

    def sample(self,total_ticks,ram_total):
        # Aggregate jiffies cover every online CPU. RSS is in GiB, like ram_total.
        scale = 100/total_ticks if total_ticks>0 else 0
        current, result = {}, []
        for path in Path('/proc').glob('[0-9]*/stat'):
            try:
                raw = path.read_text(errors='replace')
                name, rest = raw.rsplit(')',1)
                fields = rest.split()
                key = (path.parent.name, fields[19])
                ticks = int(fields[11])+int(fields[12])
                current[key] = ticks
                rss=max(0,int(fields[21]))*os.sysconf('SC_PAGE_SIZE')/G
                delta=max(0,ticks-self.last.get(key,ticks))
                result.append(dict(name=name.split('(',1)[1],pid=int(key[0]),
                    cpu=min(100,delta*scale),ram=rss,
                    ram_pct=100*rss/ram_total if ram_total>0 else 0))
            except (OSError,ValueError,IndexError):
                continue
        self.last = current
        return {k:heapq.nlargest(10,result,key=lambda r:r[k]) for k in ('cpu','ram')}


def scan(root='/', budget=25):
    """Do not cross mounts, follow links, open file contents or request elevated access."""
    start = time.monotonic()
    device = os.stat(root).st_dev
    folders, files, seen = [], [], set()
    sizes = collections.Counter()
    errors = count = 0
    stack = [(root,'Other')]
    def top(heap,item):
        if len(heap)<12:
            heapq.heappush(heap,item)
        elif item>heap[0]:
            heapq.heapreplace(heap,item)
    while stack:
        path, group = stack.pop()
        if count>=250000 or time.monotonic()-start>budget:
            break
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    count += 1
                    if count>=250000 or time.monotonic()-start>budget:
                        break
                    try:
                        s = entry.stat(follow_symlinks=False)
                    except OSError:
                        errors += 1
                        continue
                    if s.st_dev!=device:
                        continue
                    if stat.S_ISDIR(s.st_mode):
                        if entry.path in ('/proc','/dev','/sys','/run'):
                            continue
                        category = {'/var/lib/mysql':'MySQL','/var/log':'Logs',
                                    '/var/www':'Web','/var/backups':'Backups'}.get(entry.path,group)
                        stack.append((entry.path,category))
                    elif stat.S_ISREG(s.st_mode):
                        if s.st_nlink>1:
                            if s.st_ino in seen:
                                continue
                            seen.add(s.st_ino)
                        size = s.st_blocks*512/G
                        sizes[group] += size
                        sizes[path] += size
                        top(files,(size,entry.path))
            if sizes[path]:
                top(folders,(sizes[path],path))
        except OSError:
            errors += 1
    return dict(t=time.time(),files=sorted(files,reverse=True),folders=sorted(folders,reverse=True),
                groups={k:sizes[k] for k in ('MySQL','Logs','Web','Backups','Other')},
                errors=errors,truncated=bool(stack or count>=250000 or time.monotonic()-start>budget))


def main_version():
    """Resolve the same branch as the CLI, then read VERSION at its immutable SHA."""
    repo='Amiri04NG/servercore'
    try:
        ref=subprocess.check_output(
            ['/usr/bin/git','ls-remote','--exit-code','https://github.com/'+repo+'.git','refs/heads/main'],
            env={'PATH':'/usr/bin:/bin','GIT_TERMINAL_PROMPT':'0','LC_ALL':'C'},
            stderr=subprocess.DEVNULL,timeout=5,text=True)
        match=re.fullmatch(r'([0-9a-f]{40})\s+refs/heads/main',ref.strip())
        revision=match[1] if match else 'main'
    except (OSError,ValueError,subprocess.SubprocessError):
        revision='main'
    urls=[f'https://raw.githubusercontent.com/{repo}/{revision}/VERSION?check={time.time_ns()}',
          f'https://api.github.com/repos/{repo}/contents/VERSION?ref={revision}']
    versions=[]
    for url in urls:
        try:
            request=urllib.request.Request(url,headers={'Accept':'application/vnd.github.raw+json',
                'Cache-Control':'no-cache','User-Agent':'ServerCore'})
            with urllib.request.urlopen(request,timeout=4) as response:
                tag=response.read(128).decode('ascii').strip()
            if re.fullmatch(r'v?[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}',tag):
                versions.append(tag.lstrip('v'))
                if revision!='main':
                    break
        except (ValueError,OSError):
            continue
    if not versions:
        raise ValueError('GitHub main version unavailable')
    return max(versions,key=lambda v:tuple(map(int,v.split('.'))))


def release(version):
    url = 'https://api.github.com/repos/Amiri04NG/servercore/releases/latest'
    with urllib.request.urlopen(url,timeout=8) as response:
        data = json.loads(response.read(512000))
    tag = data['tag_name']
    if not re.fullmatch(r'v?\d{1,5}\.\d{1,5}\.\d{1,5}',tag):
        raise ValueError('Invalid release tag')
    return dict(tag=tag,available=newer(tag,version),
                checked=time.time())


def newer(tag,version):
    def parts(v):
        return tuple(map(int,v.lstrip('v').split('-')[0].split('.')))
    return parts(tag)>parts(version) or (parts(tag)==parts(version) and '-' in version)


def report(db,d,ssl_days,version):
    stats = db.history(24)['stats']
    lines = ['ServerCore · Daily report',d['hostname']]
    for key,(_,avg,peak) in stats.items():
        if avg is not None:
            lines.append(f'{key.upper()} avg {avg:.1f}% · peak {peak:.1f}%')
    lines += [f"Free: {d['disk_free']:.2f} GiB",f"Uptime: {d['uptime']/DAY:.1f} days"]
    trend = db.forecast(d['disk_free'])
    if trend['growth'] is not None:
        lines.append(f"Disk growth: {trend['growth']:+.3f} GiB/day")
    if ssl_days is not None:
        lines.append(f'TLS: {ssl_days} days remaining')
    with db.db() as conn:
        for kind in ('alert','recovered'):
            n = conn.execute('SELECT count(*) FROM events WHERE t>=? AND kind=?',
                             (time.time()-DAY,kind)).fetchone()[0]
            lines.append(f'{kind}: {n}')
    return '\n'.join(lines+[version])

class Hardware:
    """One sampler per host. Rates use monotonic elapsed time, never the UI poll rate."""
    def __init__(self, proc=Path('/proc'), sysfs=Path('/sys')):
        self.proc, self.sysfs = proc, sysfs
        self.before = {}
        self.last = None
        self.inventory = {}
        self.next_inventory = 0

    @staticmethod
    def read(path):
        try:
            return path.read_text(errors='replace')
        except OSError:
            return ''

    def inventory_sample(self):
        disks = []
        seen = set()
        for row in self.read(self.proc/'self/mountinfo').splitlines():
            left, sep, right = row.partition(' - ')
            parts, fs = left.split(), right.split()
            if not sep or len(parts)<5 or len(fs)<2 or parts[2] in seen:
                continue
            if fs[0] not in ('ext2','ext3','ext4','xfs','btrfs','f2fs','vfat','exfat','zfs','overlay'):
                continue
            path = parts[4].replace(r'\040',' ')
            if path != '/' and (fs[0]=='overlay' or parts[3]!='/' and fs[0]!='btrfs'):
                continue
            try:
                v = os.statvfs(path)
            except OSError:
                continue
            if v.f_blocks:
                disks.append(dict(path=path, fs=fs[0], free=round(v.f_bavail*v.f_frsize/G,3),
                                  total=round(v.f_blocks*v.f_frsize/G,3),
                                  inode_pct=round(100*(1-v.f_ffree/v.f_files),1) if v.f_files else None,
                                  used=round(100*(1-v.f_bfree/v.f_blocks),1)))
                seen.add(parts[2])
            if len(disks)>=32:
                break
        temps = []
        for p in (self.sysfs/'class/hwmon').glob('hwmon*/temp*_input'):
            value = self.read(p).strip()
            if value.lstrip('-').isdigit() and -50000 <= int(value) <= 180000:
                name = self.read(p.parent/'name').strip()
                label = self.read(p.with_name(p.name.replace('_input','_label'))).strip()
                temps.append([name, label or p.name.split('_')[0], round(int(value)/1000,1)])
            if len(temps)>=16:
                break
        gpus=[]
        for path in (self.sysfs/'class/drm').glob('card[0-9]*'):
            if not re.fullmatch('card[0-9]+',path.name):
                continue
            dev=path/'device'
            vendor=self.read(dev/'vendor').strip()
            if not vendor:
                continue
            gpu=dict(name=path.name,vendor={'0x1002':'AMD','0x10de':'NVIDIA','0x8086':'Intel'}.get(vendor,vendor))
            for key,source in [('usage','gpu_busy_percent'),('used','mem_info_vram_used'),('total','mem_info_vram_total')]:
                value=self.read(dev/source).strip()
                if value.isdigit():
                    gpu[key]=int(value)
            gpus.append(gpu)
        raw=self.read(self.proc/'cpuinfo')
        model=re.search(r'^(?:model name|Hardware|Processor)\s*:\s*(.+)$',raw,re.M)
        freq=[float(v) for v in re.findall(r'^cpu MHz\s*:\s*([0-9.]+)',raw,re.M)]
        cache=re.search(r'^cache size\s*:\s*(.+)$',raw,re.M)
        topology=set()
        sockets=set()
        drives=[]
        for path in sorted((self.sysfs/'block').glob('*')):
            if re.match(r'^(loop|ram|zram|fd|sr)\d+$',path.name):
                continue
            sectors=self.read(path/'size').strip()
            rotational=self.read(path/'queue/rotational').strip()
            drives.append(dict(name=path.name,model=self.read(path/'device/model').strip()[:96],
                capacity=int(sectors)*512/G if sectors.isdigit() else None,
                rotational=int(rotational) if rotational in ('0','1') else None))
            if len(drives)>=32:
                break
        for block in raw.strip().split('\n\n'):
            fields={k.strip():v.strip() for k,_,v in (line.partition(':') for line in block.splitlines())}
            if 'physical id' in fields and 'core id' in fields:
                sockets.add(fields['physical id'])
                topology.add((fields['physical id'],fields['core id']))
        return dict(mounts=disks, temperatures=temps, gpus=gpus, smart=smart_snapshot(),
                    model=model.group(1).strip()[:128] if model else None,
                    physical=len(topology) or None,kernel=os.uname().release,
                    mhz=round(sum(freq)/len(freq)) if freq else None,sockets=len(sockets) or None,arch=os.uname().machine,drives=drives,
                    cache=cache.group(1).strip()[:64] if cache else None)

    def sample(self):
        now = time.monotonic()
        dt = now-self.last if self.last is not None else 0
        current = {}
        def delta(key, values):
            current[key] = values
            old = self.before.get(key)
            if not old or len(old)!=len(values) or not 0 < dt <= 10:
                return None
            diff = [a-b for a,b in zip(values,old)]
            return diff if min(diff)>=0 else None

        cores = {}
        wait = {}
        for row in self.read(self.proc/'stat').splitlines():
            f = row.split()
            if f and f[0]=='cpu' and len(f)>=9:
                ticks=delta('host', list(map(int,f[1:9])))
                if ticks and sum(ticks):
                    wait={k:round(100*ticks[i]/sum(ticks),2) for k,i in [('steal',7),('iowait',4)]}
            if not f or not re.fullmatch(r'cpu\d+',f[0]) or len(f)<6:
                continue
            tick = delta(f[0],list(map(int,f[1:9])))
            cores[f[0][3:]] = (round(100*(1-(tick[3]+tick[4])/sum(tick)),1)
                                if tick and sum(tick) else None)
        net = []
        for row in self.read(self.proc/'net/dev').splitlines():
            name, _, raw = row.rpartition(':')
            name = name.strip()
            fields = raw.split()
            if not name or name=='lo' or len(fields)<16:
                continue
            rx, tx = int(fields[0]), int(fields[8])
            diff = delta('net:'+name,[rx,tx])
            counters=delta('packets:'+name,[int(fields[i]) for i in (1,9,2,10,3,11)])
            net.append(dict(name=name,transfer=[*diff,dt] if diff else None,
                            rxpps=round(counters[0]/dt,1) if counters else None,
                            txpps=round(counters[1]/dt,1) if counters else None,
                            new_errors=sum(counters[2:4]) if counters else None,
                            new_drops=sum(counters[4:]) if counters else None, rx=round(diff[0]/dt) if diff else None,
                            tx=round(diff[1]/dt) if diff else None,
                            received=rx, sent=tx, drops=int(fields[3])+int(fields[11]),
                            errors=int(fields[2])+int(fields[10])))
        devices = []
        for row in self.read(self.proc/'diskstats').splitlines():
            f=row.split()
            if len(f)<14 or re.match(r'^(loop|ram|zram|fd|sr)\d+$',f[2]):
                continue
            name=f[2]
            diff=delta('disk:'+name,[int(f[i]) for i in (3,5,6,7,9,10,12)])
            item=dict(name=name,queue=int(f[11]))
            if diff:
                reads,rs,rt,writes,ws,wt,busy=diff
                ops=reads+writes
                item.update(ops=ops,elapsed=rt+wt,read=round(rs*512/dt),write=round(ws*512/dt),
                            iops=round(ops/dt,1), latency=round((rt+wt)/ops,2) if ops else None,
                            busy=min(100,round(busy/(10*dt),1)))
            devices.append(item)
        self.last,self.before=now,current
        mem={f[0].rstrip(':'):int(f[1]) for row in self.read(self.proc/'meminfo').splitlines()
             if len(f:=row.split())>1 and f[1].isdigit()}
        pressure={}
        for resource in ('cpu','memory','io'):
            m=re.search(r'^some avg10=([0-9.]+)',self.read(self.proc/'pressure'/resource),re.M)
            if m:
                pressure[resource]=float(m[1])
        if now>=self.next_inventory:
            self.inventory=self.inventory_sample()
            self.next_inventory=now+30
        return dict(cores=cores,wait=wait,
                    available=mem['MemAvailable']/1048576 if 'MemAvailable' in mem else None,
                    free=mem['MemFree']/1048576 if 'MemFree' in mem else None,load=[float(x) for x in self.read(self.proc/'loadavg').split()[:3]],
                    cached=mem.get('Cached',0)/1048576 if 'Cached' in mem else None,
                    buffers=mem.get('Buffers',0)/1048576 if 'Buffers' in mem else None,pressure=pressure,
                    swap=mem.get('SwapTotal',0)/1048576,swap_free=mem.get('SwapFree',0)/1048576,
                    net=net[:64],devices=devices[:96],**self.inventory)


def extra_metrics(sample):
    h=sample.get('hardware') or {}
    out={}
    for group,keys in [('net',('rx','tx')),('devices',('read','write','iops','latency','busy'))]:
        for row in h.get(group,[])[:16]:
            for key in keys:
                if row.get(key) is not None:
                    out[key,row['name']]=row[key]
    if h.get('load'):
        out['load','']=h['load'][0]
    for k,v in h.get('pressure',{}).items():
        out['cpu_wait' if k=='cpu' else k,'']=v
    for k,v in h.get('wait',{}).items():
        out[k,'']=v
    return out


def smart_snapshot(path=Path('/run/servercore-smart.json')):
    try:
        info=path.lstat()
        if (info.st_uid!=0 or not stat.S_ISREG(info.st_mode) or info.st_mode&0o022
                or info.st_size>65536 or not 0<=time.time()-info.st_mtime<1800):
            return []
        rows=json.loads(path.read_text())
        if isinstance(rows,list):
            return [r for r in rows[:32] if isinstance(r,dict) and type(r.get('passed')) is bool]
    except (OSError,ValueError):
        pass
    return []


class Deviations:
    """Compare sustained load to the previous five minutes of two-second samples."""
    def __init__(self):
        self.rows=collections.deque(maxlen=150)
        self.count={}
        self.baseline={}
        self.active={}

    def update(self,d):
        import statistics
        now=d['t']
        if self.rows and not 0<now-self.rows[-1][0]<=6:
            self.__init__()
        vals={k:d[k] for k in ('cpu','ram')}
        vals.update({k:v for (k,dev),v in extra_metrics(d).items() if k in ('io','steal','memory')})
        if len(self.rows)>=60 and (not self.baseline or now-self.checked>=20):
            self.checked=now
            for key in vals:
                xs=[r[key] for _,r in self.rows if key in r]
                if len(xs)>=60:
                    mid=statistics.median(xs)
                    mad=statistics.median(abs(x-mid) for x in xs)
                    self.baseline[key]=(mid,mid+max(20 if key=='cpu' else 8,6*mad))
        for key,(mid,limit) in self.baseline.items():
            if key not in vals:
                self.count[key]=0
                continue
            value=vals[key]
            if key in self.active:
                if value<=self.active[key]['limit']-3:
                    del self.active[key]
                    self.count[key]=0
                else:
                    self.active[key]['value']=value
            else:
                self.count[key]=self.count.get(key,0)+1 if value>=limit else 0
                if self.count[key]>=6:
                    self.active[key]=dict(metric=key,value=value,baseline=mid,limit=limit,since=now)
        self.rows.append((now,vals))
        return dict(ready=bool(self.baseline), observed=sorted(vals),
                    unknown=sorted(set(self.baseline)-set(vals)),
                    items=[dict(x) for k,x in self.active.items() if k in vals])


def collect_smart():
    """Optional one-way export. No device names or arguments from the panel."""
    import tempfile
    if os.geteuid()!=0 or not Path('/usr/sbin/smartctl').is_file():
        raise SystemExit('Requires root and smartmontools')
    results=[]
    for node in sorted(Path('/sys/block').iterdir()):
        if not re.fullmatch(r'(?:sd[a-z]+|nvme[0-9]+n[0-9]+|hd[a-z]+)',node.name):
            continue
        if len(results)>=32:
            break
        try:
            cmd=['/usr/sbin/smartctl','-n','standby','-j','-H','-A','/dev/'+node.name]
            data=json.loads(subprocess.run(cmd,capture_output=True,timeout=5).stdout)
            ok=data.get('smart_status',{}).get('passed')
            if type(ok) is bool:
                results.append(dict(name=node.name,passed=ok,temp=data.get('temperature',{}).get('current'),
                                    wear=data.get('nvme_smart_health_information_log',{}).get('percentage_used')))
        except (OSError,ValueError,subprocess.TimeoutExpired):
            continue
    with tempfile.NamedTemporaryFile(mode='w',dir='/run',delete=False) as handle:
        json.dump(results,handle)
        os.fchmod(handle.fileno(),0o644)
    os.replace(handle.name,'/run/servercore-smart.json')


if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--smart-snapshot']:
        collect_smart()


class Diagnostics:
    """Explain coincident signals. No automatic changes or external requests."""
    def __init__(self):
        self.rows=collections.deque(maxlen=5)

    def update(self,d,prefs):
        h=d.get('hardware') or {}
        pressure=h.get('pressure',{})
        wait=h.get('wait',{})
        if self.rows and not 0<d['t']-self.rows[-1][0]<=5:
            self.rows.clear()
        evidence={}
        def add(kind, value, threshold):
            if value is not None and value>=threshold:
                evidence[kind]=value
        add('steal',wait.get('steal'),5)
        add('io',pressure.get('io'),5)
        add('memory',pressure.get('memory'),2)
        if d['cpu']>=prefs['cpu_limit']:
            add('cpu_wait',pressure.get('cpu'),10)
        self.rows.append((d['t'],evidence))
        findings=[]
        if len(self.rows)==5:
            for k in evidence:
                if all(k in entry for _,entry in self.rows):
                    findings.append(dict(metric=k,minimum=min(entry[k] for _,entry in self.rows)))
        missing=[k for k in ('cpu','memory','io') if pressure.get(k) is None]
        if wait.get('steal') is None:
            missing.append('steal')
        return dict(findings=findings,missing=missing,count=len(self.rows))
