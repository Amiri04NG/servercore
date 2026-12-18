"""Authenticated panel operations. No elevated filesystem privileges."""
import base64
import collections
import datetime
import email.utils
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import struct
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs

import monitor


def egress_country():
    """Ask only about this server's outbound connection, never a visitor IP."""
    try:
        req=urllib.request.Request('https://www.cloudflare.com/cdn-cgi/trace',
                                   headers={'User-Agent':'ServerCore'})
        with urllib.request.urlopen(req,timeout=4) as response:
            fields=response.read(4096).decode('ascii',errors='ignore').splitlines()
        for field in fields:
            if re.fullmatch('loc=[A-Z]{2}',field) and field[4:] not in ('XX','ZZ'):
                return field[4:]
    except (OSError,ValueError):
        pass
    return ''


def totp(secret,counter):
    digest = hmac.digest(base64.b32decode(secret),struct.pack('>Q',counter),'sha1')
    start = digest[-1]&15
    value = int.from_bytes(digest[start:start+4],'big')&0x7fffffff
    return f'{value%1000000:06d}'


def code_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def consume(factor,code):
    if not isinstance(code,str) or not code.isascii() or not code:
        return False
    if code_hash(code) in factor['codes']:
        factor['codes'].remove(code_hash(code))
        return True
    now = int(time.time()/30)
    for step in (now,now-1,now+1):
        if step>factor.get('last',0) and hmac.compare_digest(totp(factor['secret'],step),code):
            factor['last'] = step
            return True
    return False


REPO = 'https://github.com/Amiri04NG/servercore'
# Button label, dashboard fragment, public guide when private URLs are disabled.
ACTIONS = {
    'anomaly': ('Resource changes','home','monitoring-in-221'),
    'login': ('Open panel', 'home', 'sessions'),
    'logout': ('Sign in', 'home', 'sessions'),
    'failed': ('Review sign-ins', 'security', 'sessions'),
    'cpu': ('CPU history', 'history?metric=cpu', 'cpu'),
    'ram': ('RAM history', 'history?metric=ram', 'ram'),
    'disk': ('View storage', 'storage', 'disk'),
    'ssl': ('Manage TLS', 'access', 'tls'),
    'boot': ('Server overview', 'home', 'uptime'),
    'report': ('24-hour history', 'history?hours=24', 'daily-report'),
    'test': ('Notification settings', 'alerts', 'telegram'),
}


class Features:
    def __init__(self,state,base,admin):
        self.db = monitor.Store(state/'metrics.sqlite3')
        self.prefs = monitor.preferences(self.db.get('prefs',{}))
        self.version = (base/'VERSION').read_text().strip() if (base/'VERSION').exists() else 'dev'
        self.admin = admin
        self.enroll = {}
        self.clients = {}
        self.todo = collections.deque(maxlen=50)
        self.inspection = {}
        self.storage_lock = threading.Lock()
        self.release_lock = threading.Lock()
        self.ssl_days = None
        self.url = ''
        self.public_ip = ''
        self.outbound_country = ''
        self.next_location_check = 0
        self.branch_lock = threading.Lock()
        self.has_update = self.branch_info().get("available",False)
        self.proc = monitor.Processes()
        self.hardware = monitor.Hardware()
        self.deviations = monitor.Deviations()
        self.diagnostics = monitor.Diagnostics()
        self.last_cost=None
        self.batch = []
        self.last_trend = self.last_scan = 0
        self.trend = dict(days=None,growth=None)
        self.processes = {}
        self.boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()

    def locate(self,d,now):
        if self.prefs['country'] or now<self.next_location_check:
            return
        if monitor.country(self.public_ip or d.get('ip','')):
            self.next_location_check=now+86400
            return
        self.outbound_country=egress_country()
        self.next_location_check=now+(86400 if self.outbound_country else 900)

    def flush(self):
        if self.batch:
            try:
                self.db.record(self.batch)
            except (sqlite3.Error, OSError) as exc:
                if not getattr(self,'history_error',False):
                    print(json.dumps(dict(event='history_write_failed',error=type(exc).__name__)),flush=True)
                self.history_error=True
                return False
            self.history_error=False
            self.batch.clear()
        return True

    def sample(self,d,total_ticks):
        start=time.monotonic()
        usage=time.process_time()
        if self.last_cost and start>self.last_cost[0]:
            d['panel_cpu']=round(100*(usage-self.last_cost[1])/(start-self.last_cost[0]),2)
        self.last_cost=(start,usage)
        try:
            d['panel_rss']=int(Path('/proc/self/statm').read_text().split()[1])*os.sysconf('SC_PAGE_SIZE')/monitor.G
        except (OSError,ValueError,IndexError):
            d['panel_rss']=None
        if self.batch and self.batch[0]['t']//60!=d['t']//60:
            if not self.flush():
                # Keep live readings available and limit pending data to one minute.
                self.batch.clear()
        try:
            d["hardware"] = self.hardware.sample()
        except (OSError, ValueError, OverflowError):
            d["hardware"] = {}
        d["deviations"]=self.deviations.update(d)
        d['diagnostics']=self.diagnostics.update(d,self.prefs)
        self.batch.append(d)
        if len(self.batch)>=5 or getattr(self,'last_minute',None)!=d['t']//60:
            self.flush()
            self.last_minute=d['t']//60
        self.processes = self.proc.sample(total_ticks,d['ram_total'])
        if d['t']-self.last_trend>60:
            try:
                self.trend = self.db.forecast(d['disk_free'])
            except (sqlite3.Error, OSError):
                self.trend = {}
                self.history_error=True
            self.last_trend = d['t']
        if self.public_ip:
            d['ip'] = self.public_ip
        manual=self.prefs['country']
        local=monitor.country(d['ip']) if not manual else ''
        d.update(history_error=getattr(self,'history_error',False),processes=self.processes,trend=self.trend,ssl_days=self.ssl_days,
                 country=manual or local or self.outbound_country,
                 country_source='manual' if manual else 'local' if local else 'egress',
                 has_update=self.has_update,sample_ms=round((time.monotonic()-start)*1000,2))

    def client(self,handler):
        ip = handler.headers.get('X-Forwarded-For','').split(',')[-1].strip()
        try:
            ip = str(ipaddress.ip_address(ip))
        except ValueError:
            ip = handler.client_address[0]
        agent = handler.headers.get('User-Agent','')[:500]
        device = next((k for k in ('Android','iPhone','iPad','Windows','Macintosh','Linux') if k in agent),'—')
        browser = next((k for k in ('Edg','Firefox','Chrome','Safari') if k+'/' in agent),'—')
        return dict(ip=ip,device=device,browser=browser,country=monitor.country(ip),t=time.time())

    def notification_button(self, key, tag=None):
        if key == 'version':
            if tag and re.fullmatch(r'v?\d{1,5}\.\d{1,5}\.\d{1,5}', tag):
                return dict(text='GitHub release', url=REPO+'/releases/tag/'+tag)
            return dict(text='GitHub · ServerCore', url=REPO)
        label, fragment, guide = ACTIONS[key]
        if self.prefs['panel_link']:
            # Resolve the current address at delivery, including immediately after
            # startup or a port/path change. Never derive it from request headers.
            try:
                base = self.admin({'op':'status', 'url_only':True}, 5)['url']
                if re.fullmatch(r'https://[A-Za-z0-9.-]+:[2-5][0-9]{4}/[A-Za-z0-9]{10,32}/',base):
                    return dict(text=label, url=base+'#'+fragment)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return dict(text='Guide · '+label, url=REPO+'/blob/main/V2.md#'+guide)

    def audit(self,kind,client):
        msg = ' · '.join(client[k] for k in ('ip','country','device','browser') if client[k])
        self.db.event(kind,msg)
        if self.prefs[kind]:
            self.todo.append((kind,msg))

    def check(self,code):
        factor = self.db.get('factor')
        if not factor:
            return True
        if consume(factor,code):
            self.db.put('factor',factor)
            return True
        return False

    def security(self,sid,sessions):
        self.clients = {k:v for k,v in self.clients.items() if k in sessions}
        return dict(enabled=bool(self.db.get('factor')),**self.db.event_page(True),
                    clients=[dict(v,current=k==sid) for k,v in self.clients.items()])

    def factor(self,sid,sessions,op,code):
        if op=='start':
            if self.db.get('factor'):
                raise ValueError('Already enabled')
            secret = base64.b32encode(secrets.token_bytes(20)).decode()
            self.enroll = {sid:(time.time()+300,secret)}
            return dict(secret=secret)
        if op=='enable':
            until,secret = self.enroll.get(sid,(0,''))
            factor = dict(secret=secret,codes=[])
            if until<time.time() or not consume(factor,code):
                raise ValueError('Invalid or expired code')
            codes = [secrets.token_hex(8) for _ in range(8)]
            factor['codes'] = list(map(code_hash,codes))
            self.db.put('factor',factor)
        elif op=='disable':
            if not self.db.get('factor') or not self.check(code):
                raise ValueError('Invalid code')
            self.db.put('factor',None)
        elif op!='revoke':
            raise ValueError('Unknown action')
        self.enroll.clear()
        for other in list(sessions):
            if other!=sid:
                del sessions[other]
        return dict(ok=True,codes=codes if op=='enable' else [])

    def storage(self):
        try:
            data = monitor.scan()
            try:
                totals = self.admin({'op':'usage'},25)
                data['groups'].update(totals['groups'])
                data['verified'] = list(totals['groups'])
            except (OSError,ValueError,KeyError):
                pass
            self.inspection = data
        finally:
            self.storage_lock.release()

    def scan(self):
        if time.time()-self.last_scan<60 or not self.storage_lock.acquire(False):
            raise ValueError('Scan in progress or started within the last minute')
        self.last_scan = time.time()
        threading.Thread(target=self.storage,daemon=True).start()
        return dict(ok=True)

    def branch_info(self):
        item=self.db.get('main_version',{})
        item.pop('notes',None)
        item['available']=bool(item.get('tag') and monitor.newer(item['tag'],self.version))
        return item

    def check_main(self):
        with self.branch_lock:
            data=self.branch_info()
            try:
                tag=monitor.main_version()
                if monitor.newer(self.version,tag):
                    raise ValueError('Outdated branch response')
                data=dict(tag=tag,success=time.time())
            except (OSError,ValueError):
                # Retain the last verified version during temporary network outages.
                data['error']='unavailable'
            data['checked']=time.time()
            self.db.put('main_version',data)
            return self.releases()

    def releases(self,refresh=False):
        if refresh and self.release_lock.acquire(False):
            try:
                old = self.db.get('release',{})
                if time.time()-old.get('checked',0)>60:
                    try:
                        data = monitor.release(self.version)
                    except urllib.error.HTTPError as error:
                        data = dict(error='empty' if error.code==404 else 'unavailable',checked=time.time())
                    except (ValueError,OSError,KeyError,TypeError):
                        data = dict(error='unavailable',checked=time.time())
                    self.db.put('release',data)
            finally:
                self.release_lock.release()
        result = self.db.get('release',{})
        result.pop('notes',None)
        if result.get('tag'):
            result['available'] = monitor.newer(result['tag'],self.version)
        branch=self.branch_info()
        self.has_update=branch['available'] or bool(result.get('available'))
        return dict(release=result,branch=branch,available=self.has_update,version=self.version,
                    trusted=Path('/etc/servercore/release-signers').is_file(),
                    status=Path('/run/servercore-update.status').read_text()[:100]
                    if Path('/run/servercore-update.status').is_file() else '')

    def post(self,path,data):
        if path=='read-alerts':
            return self.db.read_through(data.get('snapshot'))
        if path=='preferences':
            prefs = monitor.preferences(data)
            self.db.put('prefs',prefs)
            self.prefs = prefs
            return prefs
        if path=='scan':
            return self.scan()
        if path=='refresh':
            return self.check_main()
        raise ValueError('Unknown action')

    def get(self,path,query):
        if path=='traffic':
            args=parse_qs(query)
            return self.db.traffic(args.get('device',[''])[0],int(args.get('hours',['24'])[0]))
        if path=='explore':
            args=parse_qs(query)
            return self.db.explore(args.get('metric',['cpu'])[0],args.get('device',[''])[0],int(args.get('hours',['1'])[0]))
        if path=='history':
            return self.db.history(int(parse_qs(query).get('hours',['24'])[0]))
        if path=='preferences':
            if query=='summary=1':
                return dict(prefs=self.prefs,unread=self.db.unread())
            return dict(prefs=self.prefs,**self.db.event_page())
        if path=='events':
            args=parse_qs(query,keep_blank_values=True)
            scope=args.get('scope',[''])[0]
            page=args.get('page',['0'])[0]
            snapshot=args.get('snapshot',[None])[0]
            if (scope not in ('alerts','security') or not re.fullmatch('[0-9]{1,6}',page)
                    or (snapshot is not None and not re.fullmatch('[0-9]{1,19}',snapshot))):
                raise ValueError('Invalid event page')
            return self.db.event_page(scope=='security',int(page),int(snapshot) if snapshot else None)
        if path=='storage':
            return dict(self.inspection,running=self.storage_lock.locked())
        if path=='updates':
            return self.releases()
        raise ValueError('Unknown section')

    def alerts(self,current,config,send):
        next_ssl = next_release = next_main = 0
        last = {}
        while True:
            try:
                now = time.time()
                if self.url and not self.public_ip and now>=next_ssl-3590:
                    try:
                        import socket
                        from urllib.parse import urlsplit
                        if self.url:
                            address = socket.gethostbyname(urlsplit(self.url).hostname)
                            if ipaddress.ip_address(address).is_global:
                                self.public_ip = address
                    except (OSError,ValueError):
                        pass
                if now>=next_ssl:
                    next_ssl = now+300
                    try:
                        info = self.admin({'op':'status'},6)
                        self.url = info['url']
                        self.ssl_days = -1 if info['expiry']=='Unknown' else int(
                            (email.utils.parsedate_to_datetime(info['expiry']).timestamp()-now)//86400)
                        next_ssl = now+3600
                    except (OSError,ValueError,KeyError,TypeError):
                        self.ssl_days = None
                self.locate(current(),now)
                if now>=next_main:
                    next_main=now+300
                    if now-self.branch_info().get('checked',0)>=60:
                        self.check_main()
                if now>=next_release:
                    next_release = now+6*3600
                    self.releases(True)
                c,d = config(),current()
                if d and now-d['t']<30:
                    self.evaluate(c,d,send,now,last)
            except Exception:
                print('Notification check failed',flush=True)
            time.sleep(10)

    def evaluate(self,c,d,send,now,last):
        prefs = self.prefs
        ready = bool(c.get('token') and c.get('uid'))
        def emit(key,kind,message,tag=None):
            if key not in ('login','logout') and key in last and now-last[key]<60:
                return False
            last[key] = now
            self.db.event(kind,message)
            if ready:
                try:
                    text = message if key=='report' else 'ServerCore · '+d['hostname']+'\n'+message
                    send(c,text,self.notification_button(key,tag))
                except ValueError:
                    self.db.event('error','Telegram delivery failed')
                    return False
            return True
        labels = {'login':'Signed in', 'logout':'Signed out', 'failed':'Failed sign-in'}
        for _ in range(len(self.todo)):
            kind,msg = self.todo.popleft()
            if ready and prefs[kind]:
                emit(kind,'notice',labels[kind]+' · '+msg)
        for k in ('cpu','ram','disk','ssl'):
            value = self.ssl_days if k=='ssl' else d[k]
            if not prefs[k] or value is None:
                continue
            old = self.db.get('active_'+k,False)
            limit = prefs.get(k+'_limit',0)
            target = value<=7 if k=='ssl' else value>=limit-(5 if old else 0)
            if old!=target:
                msg = ('⚠ ' if target else '✓ Recovered · ')+k.upper()+f' {value:.1f}'+(' days' if k=='ssl' else '%')
                if (not target and not prefs['recovery']) or emit(k,'alert' if target else 'recovered',msg):
                    self.db.put('active_'+k,target)
        if prefs.get('anomaly') and d.get('deviations',{}).get('ready'):
            active=d['deviations']['items']
            signature=sorted(x['metric'] for x in active)
            old=self.db.get('deviation_keys',[])
            # Missing input is unknown, never evidence of recovery.
            missing=set(old)-set(d['deviations'].get('observed',old))
            signature=sorted(set(signature)|missing)
            if old!=signature and not active and missing:
                self.db.put('deviation_keys',signature)
            elif old!=signature:
                message='Sustained change · '+', '.join(
                    f"{x['metric']} {x['value']:.1f}% (median {x['baseline']:.1f}%)" for x in active)
                if (not active and not prefs['recovery']) or emit('anomaly','alert' if active else 'recovered',
                        message if active else 'Resource usage returned to baseline'):
                    self.db.put('deviation_keys',signature)
        self.finish_notifications(c,d,now,ready,emit)

    def finish_notifications(self,c,d,now,ready,emit):
        prefs=self.prefs
        boot = self.db.get('boot')
        if boot!=self.boot and (not boot or not prefs['reboot'] or emit('boot','notice','Server restarted')):
            self.db.put('boot',self.boot)
        versions = self.releases()
        release = versions['branch'] if versions['branch']['available'] else versions['release']
        if ready and prefs['update'] and release.get('available') and self.db.get('announced')!=release['tag']:
            tag = None if versions['branch']['available'] else release['tag']
            if emit('version','notice','Update available · '+release['tag'],tag):
                self.db.put('announced',release['tag'])
        utc = datetime.datetime.fromtimestamp(now,datetime.timezone.utc)
        day = utc.date().isoformat()
        if ready and prefs['daily'] and utc.strftime('%H:%M')>=prefs['hour'] and self.db.get('sent')!=day:
            if emit('report','daily',monitor.report(self.db,d,self.ssl_days,self.version)):
                self.db.put('sent',day)
