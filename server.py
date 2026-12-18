#!/usr/bin/env python3
import ipaddress
import os, time, json, socket, threading, re, urllib.request, urllib.error, collections, math, secrets, hashlib, hmac
import ssl
from html import escape
from urllib.parse import urlsplit, parse_qs
# SERVERCORE_ACCESS_HANDOFF_V2
# ServerCore Sanaei-inspired optimization patch v1
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
BASE=Path(__file__).resolve().parent
STATE=Path(os.environ.get('SERVERCORE_STATE_DIR',os.environ.get('STATE_DIRECTORY','/var/lib/servercore')))
STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
CFG=STATE/'config.json'
ADMIN_SOCKET=os.environ.get('SERVERCORE_ADMIN_SOCKET','/run/servercore-admin.sock')
SAMPLE_SECONDS = 2
LIVE_SECONDS = 120
lock=threading.Lock(); history=collections.deque(maxlen=3600//SAMPLE_SECONDS+1); current={}; prev=None
def config():
    with lock:
        try: return json.loads(CFG.read_text())
        except FileNotFoundError: return {}
def save(d):
    with lock:
        tmp=CFG.with_suffix('.tmp'); fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f: json.dump(d,f)
        os.replace(tmp,CFG)
def send(c,msg,button):
    if not c.get('token') or not c.get('uid'): raise ValueError('Save bot token and user ID first.')
    payload = {'chat_id':c['uid'], 'text':msg,
               'reply_markup':{'inline_keyboard':[[button]]}}
    req=urllib.request.Request('https://api.telegram.org/bot'+c['token']+'/sendMessage',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=8) as r: ok=json.load(r).get('ok')
    except (OSError,ValueError): raise ValueError('Telegram request failed. Check token, user ID, /start and network.') from None
    if not ok: raise ValueError('Telegram did not accept the message.')
def readcpu():
    a=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9])); return sum(a),a[3]+a[4]
def localip():
    # Discover the outbound interface without embedding a server-specific IP.
    try:
        target=socket.getaddrinfo('one.one.one.one',80,socket.AF_INET,socket.SOCK_DGRAM)[0][4]
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(target)
            return s.getsockname()[0]
    except OSError:
        return 'Unavailable'
HOST=socket.gethostname(); IP=localip(); OS='Linux'
try: OS=next(x.split('=',1)[1].strip('"') for x in Path('/etc/os-release').read_text().splitlines() if x.startswith('PRETTY_NAME='))
except (OSError,StopIteration): pass
G=1024**3
def sample():
    global prev
    cpu_now=readcpu(); cpu_old=prev; prev=cpu_now
    # A utilization percentage requires two valid counter readings.
    if cpu_old is None:
        return
    total=cpu_now[0]-cpu_old[0]
    idle=cpu_now[1]-cpu_old[1]
    if total<=0 or idle<0 or idle>total:
        return
    raw_cpu=100*(1-idle/total)
    raw_cpu=max(0.0,min(100.0,raw_cpu))
    # Use the same /proc/stat interval and denominator for host and process CPU.
    cpu=raw_cpu
    m={x.split(':')[0]:int(x.split()[1])*1024 for x in Path('/proc/meminfo').read_text().splitlines() if x.split(':')[0] in ('MemTotal','MemAvailable')}; rt=m['MemTotal']; ru=rt-m['MemAvailable']; s=os.statvfs('/'); dt=s.f_blocks*s.f_frsize; du=(s.f_blocks-s.f_bfree)*s.f_frsize; df=s.f_bavail*s.f_frsize
    disk=100*du/dt if dt else 0.0
    d=dict(t=time.time(),cpu=cpu,ram=100*ru/rt,disk=max(0.0,min(100.0,disk)),cores=os.cpu_count(),ram_total=rt/G,ram_used=ru/G,disk_total=dt/G,disk_used=du/G,disk_free=df/G,uptime=float(Path('/proc/uptime').read_text().split()[0]),hostname=HOST,ip=IP,os=OS)
    try:
        v2.sample(d,total)
    except OSError:
        d.update(processes={},trend={},country='',ssl_days=None)
    with lock:
        current.clear(); current.update(d); history.append({k:d[k] for k in ('t','cpu','ram','disk')})
stop_sampling=threading.Event()

def sampler():
    deadline = time.monotonic()
    while not stop_sampling.is_set():
        try: sample()
        except Exception as exc:
            print(json.dumps(dict(event='sample_failed',error=type(exc).__name__)),flush=True)
        deadline += SAMPLE_SECONDS
        now = time.monotonic()
        if deadline <= now:
            deadline = now + SAMPLE_SECONDS
        stop_sampling.wait(deadline-now)
def snapshot():
    with lock:
        return dict(current)

def alerts():
    v2.alerts(snapshot,config,send)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def reply(self,status,data,typ='application/json'):
        b=json.dumps(data).encode() if typ=='application/json' else data
        self.send_response(status);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'");self.end_headers();self.wfile.write(b)
    def allowed(self):
        return self.headers.get('Host','').split(':')[0] in ('localhost','127.0.0.1')
    def html_page(self,filename):
        page=(BASE/filename).read_text(encoding='utf-8')
        try: version=(BASE/'VERSION').read_text(encoding='utf-8').strip()
        except OSError: version='dev'
        page=page.replace('__SERVERCORE_VERSION__',escape(version))
        if filename=='login.html':
            # Existing accounts keep their protection until they verify and opt out.
            if not v2.db.get('factor'):
                page=re.sub(r'<!--legacy-->.*?<!--/legacy-->','',page,flags=re.S)
        return self.reply(200,page.encode('utf-8'),'text/html; charset=utf-8')

    def do_GET(self):
        if not self.allowed(): return self.reply(403,{'error':'Local access only'})
        if self.path in ('/','/settings'):
            return self.html_page('index.html' if self.path=='/settings' else 'dashboard.html')
        if self.path in ('/api/status','/api/status?live=1'):
            with lock:
                d=dict(current)
                if self.path.endswith('?live=1'):
                    # Keep frequent mobile responses independent of the full hour.
                    cutoff=d.get('t',0)-LIVE_SECONDS
                    recent=[]
                    for point in reversed(history):
                        if point['t']<cutoff:
                            break
                        recent.append(point)
                    d['history']=recent[::-1]
                    d['window']=LIVE_SECONDS
                else:
                    d['history']=list(history)
            d['age']=max(0,time.time()-d.get('t',0))
            return self.reply(200,d) if 't' in d and d['age']<20 else self.reply(503,{'error':'Waiting for fresh data'})
        if self.path=='/api/config':
            c=config();return self.reply(200,{'uid':c.get('uid',''),'configured':bool(c.get('token'))})
        return self.reply(404,{'error':'Not found'})
    def do_POST(self):
        if not self.allowed() or self.headers.get('X-ServerCore')!='1' or self.headers.get('Content-Type')!='application/json': return self.reply(403,{'error':'Forbidden'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=4096:
                return self.reply(400,{'error':'Invalid request'})
            d=json.loads(self.rfile.read(n))
            if not isinstance(d,dict):
                return self.reply(400,{'error':'Invalid request'})
            if self.path=='/api/config':
                c=config(); token=d.get('token') or c.get('token','');uid=d.get('uid','')
                if not isinstance(token,str) or not re.fullmatch(r'[0-9]{5,16}:[A-Za-z0-9_-]{20,100}',token):raise ValueError('Invalid bot token format.')
                if not isinstance(uid,str) or not re.fullmatch(r'[1-9][0-9]{0,18}',uid):raise ValueError('Enter a positive numeric Telegram user ID.')
                save({'token':token,'uid':uid});return self.reply(200,{'ok':True})
            if self.path=='/api/test':
                send(config(),'✅ ServerCore test message\n'+HOST,v2.notification_button('test'))
                return self.reply(200,{'ok':True})
            return self.reply(404,{'error':'Not found'})
        except ValueError as e:return self.reply(400,{'error':str(e) if not isinstance(e,json.JSONDecodeError) else 'Invalid JSON'})
        except (RecursionError,TypeError):return self.reply(400,{'error':'Invalid request'})
        except Exception:return self.reply(500,{'error':'Request failed'})

# Authentication is checked before every protected route.
AUTH_STATE = STATE/'password-v2.json'
AUTH_SOURCE = AUTH_STATE if AUTH_STATE.is_file() else BASE/'auth.json'
if not AUTH_SOURCE.is_file():
    raise RuntimeError('Password file is missing. Run the ServerCore installer first.')
AUTH = json.loads(AUTH_SOURCE.read_text())
SALT = bytes.fromhex(AUTH['salt']); HASH = bytes.fromhex(AUTH['hash'])
# Legacy installations without an iterations field retain their old verifier
# until the administrator changes the password; new installs use 600,000.
PBKDF2_ITERATIONS = int(AUTH.get('iterations', 1000))
if len(SALT)!=16 or len(HASH)!=32 or not 1000 <= PBKDF2_ITERATIONS <= 2000000:
    raise RuntimeError('Invalid password credentials')
auth_lock = threading.Lock(); sessions = {}; failures = 0; blocked_until = 0.0
login_inflight=0
LOGIN_MAX_FAILURES=5
LOGIN_MAX_INFLIGHT=2
LOGIN_BLOCK_SECONDS=300


def valid_access_host(domain):
    if not isinstance(domain,str):
        return False
    if re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',domain):
        return True
    try:
        addr=ipaddress.IPv4Address(domain)
        return addr.is_global and not addr.is_multicast
    except ValueError:
        return False


def verify_password(password,second=None,retire=False):
    """Verify PBKDF2 outside auth_lock while reserving a bounded attempt slot."""
    global failures, blocked_until, login_inflight
    with auth_lock:
        now=time.monotonic()
        if now<blocked_until:
            return 'blocked',None,None
        if blocked_until:
            failures=0; blocked_until=0.0
        if failures+login_inflight>=LOGIN_MAX_FAILURES:
            blocked_until=now+LOGIN_BLOCK_SECONDS
            return 'blocked',None,None
        if login_inflight>=LOGIN_MAX_INFLIGHT:
            return 'busy',None,None
        login_inflight+=1
        salt_snapshot,hash_snapshot=SALT,HASH
    try:
        candidate=hashlib.pbkdf2_hmac('sha256',password.encode(),salt_snapshot,PBKDF2_ITERATIONS)
    except Exception:
        with auth_lock:
            login_inflight-=1
        raise
    with auth_lock:
        login_inflight-=1
        if salt_snapshot!=SALT or hash_snapshot!=HASH:
            return 'changed',salt_snapshot,hash_snapshot
        if not hmac.compare_digest(candidate,hash_snapshot) or (second is not None and not v2.check(second,retire)):
            failures+=1
            if failures>=LOGIN_MAX_FAILURES:
                blocked_until=time.monotonic()+LOGIN_BLOCK_SECONDS
            return 'invalid',salt_snapshot,hash_snapshot
        failures=0
        blocked_until=0.0
        return 'ok',salt_snapshot,hash_snapshot

admin_job_lock=threading.Lock(); admin_job={'state':'idle'}
handoffs={}
def admin_call(req,timeout=220):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout);sock.connect(ADMIN_SOCKET);sock.sendall(json.dumps(req).encode()+b'\n')
        with sock.makefile('rb') as f: r=json.loads(f.readline(16384))
    if 'error' in r: raise ValueError(r['error'])
    return r
def admin_worker(req):
    try:
        result={'state':'done',**admin_call(req)}
    except Exception as e:
        result={'state':'error','error':str(e) if isinstance(e,ValueError) else 'Operation failed; check server journal'}
        token=req.get('handoff_token')
        if token:
            with auth_lock: handoffs.pop(token,None)
    if req.get('handoff_token') and result.get('state')=='done' and not result.get('pending'):
        with auth_lock: handoffs.pop(req['handoff_token'],None)
    with admin_job_lock:
        admin_job.clear()
        admin_job.update(result)
from features import Features
v2 = Features(STATE,BASE,admin_call)

def ttl():
    return v2.prefs['ttl']*60

class AuthHandler(Handler):
    timeout=15
    def end_headers(self):
        if getattr(self,'session_cookie',None): self.send_header('Set-Cookie',self.session_cookie)
        super().end_headers()
    def session(self):
        try:
            c=SimpleCookie(); c.load(self.headers.get('Cookie','')); sid=c['sc_session'].value
        except (KeyError,CookieError): return None
        now=time.monotonic()
        with auth_lock:
            for k,v in list(sessions.items()):
                if now-v>=ttl(): sessions.pop(k,None)
            if sid not in sessions: return None
            return sid
    def redeem_handoff(self, token):
        access=self.headers.get('X-ServerCore-Access','')
        now=time.monotonic()
        with auth_lock:
            for k,v in list(sessions.items()):
                if now-v>=ttl(): sessions.pop(k,None)
            record=handoffs.pop(token,None)
            valid_record=bool(
                record and record.get('expires',0)>=now
                and record.get('url')==access
                and record.get('sid') in sessions
            )
            if valid_record:
                sessions.pop(record['sid'],None)
                sid=secrets.token_urlsafe(32)
                sessions[sid]=now
                v2.clients[sid]=v2.clients.pop(record['sid'],{})
        if not valid_record:
            return self.reply(403,{'error':'Invalid or expired access handoff'})
        parsed=urlsplit(access)
        if parsed.scheme!='https' or not parsed.path.startswith('/') or parsed.path=='/':
            with auth_lock: sessions.pop(sid,None)
            return self.reply(403,{'error':'Invalid access destination'})
        self.session_cookie='sc_session='+sid+'; Path=/; Max-Age='+str(ttl())+'; Secure; HttpOnly; SameSite=Strict'
        # The one-time token proves the previous authenticated session. Confirm
        # the new route automatically; retry briefly if the apply worker holds admin.lock.
        for _ in range(10):
            try:
                admin_call({'op':'confirm','via':access},3)
                break
            except Exception:
                time.sleep(.25)
        self.send_response(303)
        self.send_header('Location',parsed.path+'#access-success')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.end_headers()
    def do_GET(self):
        if not self.allowed(): return self.reply(403,{'error':'Forbidden'})
        parsed=urlsplit(self.path)
        if parsed.path=='/':
            handoff=parse_qs(parsed.query).get('handoff',[])
            if len(handoff)==1: return self.redeem_handoff(handoff[0])
            if not self.session():
                return self.html_page('login.html')
        if not self.session(): return self.reply(401,{'error':'Login required'})
        if parsed.path.startswith('/api/v2/'):
            section=parsed.path.split('/')[-1]
            if section=='security':
                sid=self.session()
                with auth_lock:
                    if sid not in sessions: return self.reply(401,{'error':'Login required'})
                    data=v2.security(sid,sessions)
                return self.reply(200,data)
            try: return self.reply(200,v2.get(section,parsed.query))
            except ValueError as e: return self.reply(400,{'error':str(e)})
        if parsed.path=='/api/panel-access':
            try: return self.reply(200,admin_call({'op':'status'},3))
            except Exception: return self.reply(503,{'error':'Settings service busy; retry shortly.'})
        if parsed.path=='/api/access-job':
            with admin_job_lock: return self.reply(200,dict(admin_job))
        return super().do_GET()
    def do_POST(self):
        global failures, blocked_until, SALT, HASH, PBKDF2_ITERATIONS
        if not self.allowed() or self.headers.get('X-ServerCore')!='1' or self.headers.get('Content-Type')!='application/json': return self.reply(403,{'error':'Forbidden'})
        if self.path=='/api/login':
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1024: raise ValueError()
                d=json.loads(self.rfile.read(n)); p=d.get('password','')
                if not isinstance(p,str) or len(p)>128: raise ValueError()
            except (ValueError,TypeError,AttributeError): return self.reply(400,{'error':'Invalid request'})
            client=v2.client(self)
            result,salt_snapshot,hash_snapshot=verify_password(p,d.get('code') or '',d.get('retire') is True)
            if result=='invalid': v2.audit('failed',client)
            if result=='blocked': return self.reply(429,{'error':'Too many attempts. Try again in 5 minutes.'})
            if result=='busy': return self.reply(503,{'error':'Login check is busy. Please retry in a moment.'})
            if result!='ok': return self.reply(401,{'error':'Sign-in failed. Check your credentials.'})
            with auth_lock:
                # Reject a login computed against a password that changed meanwhile.
                if salt_snapshot!=SALT or hash_snapshot!=HASH:
                    return self.reply(401,{'error':'Credentials changed. Please try again.'})
                now=time.monotonic()
                for k,v in list(sessions.items()):
                    if now-v>=ttl(): sessions.pop(k,None)
                while len(sessions)>=32: sessions.pop(min(sessions,key=sessions.get))
                sid=secrets.token_urlsafe(32); sessions[sid]=time.monotonic()
                v2.clients={k:v for k,v in v2.clients.items() if k in sessions}
                v2.clients[sid]=client
            v2.audit('login',client)
            self.session_cookie='sc_session='+sid+'; Path=/; Max-Age='+str(ttl())+'; Secure; HttpOnly; SameSite=Strict'
            return self.reply(200,{'ok':True})
        sid=self.session()
        if not sid: return self.reply(401,{'error':'Login required'})
        if self.path.startswith('/api/v2/'):
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096: raise ValueError('Invalid request')
                data=json.loads(self.rfile.read(n))
                if not isinstance(data,dict): raise ValueError('Invalid request')
                section=self.path.split('/')[-1]
                if section in ('revoke','install'):
                    password=data.get('password')
                    if not isinstance(password,str) or len(password)>128: raise ValueError('Password required')
                    result,salt,digest=verify_password(password)
                    if result!='ok': raise ValueError('Password rejected or temporarily locked')
                    with auth_lock:
                        if sid not in sessions or salt!=SALT or digest!=HASH:
                            return self.reply(401,{'error':'Login required'})
                        if section=='revoke':
                            return self.reply(200,v2.revoke(sid,sessions))
                    latest=v2.releases()['release']
                    if not latest.get('available') or latest['tag']!=data.get('tag'):
                        raise ValueError('Check for updates first')
                    return self.reply(202,admin_call({'op':'install','tag':latest['tag']},6))
                return self.reply(200,v2.post(section,data))
            except (TypeError,ValueError) as e:
                return self.reply(400,{'error':str(e)})
            except OSError:
                return self.reply(503,{'error':'Administrator service unavailable'})
        if self.path=='/api/manage-access':
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096: raise ValueError()
                d=json.loads(self.rfile.read(n)); op=d.get('op'); pw=d.get('current','')
                if op not in ('apply','issue','renew','confirm','rollback') or not isinstance(pw,str) or len(pw)>128: raise ValueError()
            except (ValueError,TypeError,AttributeError): return self.reply(400,{'error':'Invalid request'})
            if op!='issue':
                result,salt_snapshot,hash_snapshot=verify_password(pw)
                if result=='blocked': return self.reply(429,{'error':'Try again in 5 minutes.'})
                if result=='busy': return self.reply(503,{'error':'Password check is busy. Please retry in a moment.'})
                if result=='invalid': return self.reply(400,{'error':'Incorrect current password'})
                if result!='ok': return self.reply(409,{'error':'Credentials changed. Please retry.'})
                with auth_lock:
                    if sid not in sessions or salt_snapshot!=SALT or hash_snapshot!=HASH:
                        return self.reply(401,{'error':'Login required'})
            else:
                # Issuing a certificate does not change panel access; the authenticated
                # session is sufficient. Applying the new address still requires password.
                with auth_lock:
                    if sid not in sessions: return self.reply(401,{'error':'Login required'})
            cfg=d.get('config',{})
            handoff_url=None
            token=None
            if op=='apply':
                if not isinstance(cfg,dict): return self.reply(400,{'error':'Invalid access settings'})
                domain=cfg.get('domain')
                port=cfg.get('port')
                path=cfg.get('path')
                if (not valid_access_host(domain)
                    or type(port)!=int or not 20000<=port<=59999
                    or not isinstance(path,str) or not re.fullmatch(r'[A-Za-z0-9]{10}',path)):
                    return self.reply(400,{'error':'Invalid access settings'})
                target=f'https://{domain}:{port}/{path}/'
                token=secrets.token_urlsafe(32)
                handoff_url=target+'?handoff='+token
            with admin_job_lock:
                if admin_job.get('state')=='running': return self.reply(409,{'error':'An operation is already running'})
                admin_job.clear(); admin_job.update(state='running')
            req={'op':op,'config':cfg,'via':self.headers.get('X-ServerCore-Access','')}
            if token:
                req['handoff_token']=token
                req['handoff_url']=handoff_url
                now=time.monotonic()
                with auth_lock:
                    for key,value in list(handoffs.items()):
                        if value.get('expires',0)<now: handoffs.pop(key,None)
                    if len(handoffs)>=64:
                        oldest=min(handoffs,key=lambda key:handoffs[key].get('expires',0))
                        handoffs.pop(oldest,None)
                    handoffs[token]={'sid':sid,'url':target,'expires':now+300}
            threading.Thread(target=admin_worker,args=(req,),daemon=True).start()
            response={'ok':True}
            if handoff_url: response['handoff_url']=handoff_url
            return self.reply(202,response)
        if self.path=='/api/change-password':
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1024:
                    raise ValueError()
                d=json.loads(self.rfile.read(n))
                old=d.get('current','')
                new=d.get('password','')
                if not isinstance(old,str) or len(old)>128:
                    raise ValueError()
                if not isinstance(new,str):
                    raise ValueError()
            except (ValueError,TypeError,AttributeError):
                return self.reply(400,{'error':'Invalid request'})

            if not (
                re.fullmatch(r'[A-Za-z0-9@#%_(&)!$]{12,128}',new)
                and re.search(r'[A-Z]',new)
                and re.search(r'[a-z]',new)
                and re.search(r'[0-9]',new)
                and re.search(r'[@#%_(&)!$]',new)
            ):
                return self.reply(400,{'error':'Use 12-128 characters including uppercase, lowercase, number and symbol.'})

            if old==new:
                return self.reply(400,{'error':'Choose a different password'})
            result,salt_snapshot,hash_snapshot=verify_password(old)
            if result=='blocked': return self.reply(429,{'error':'Try again in 5 minutes.'})
            if result=='busy': return self.reply(503,{'error':'Password check is busy. Please retry in a moment.'})
            if result=='invalid': return self.reply(400,{'error':'Incorrect current password'})
            if result!='ok': return self.reply(409,{'error':'Credentials changed. Please retry.'})

            with auth_lock:
                if sid not in sessions:
                    return self.reply(401,{'error':'Login required'})
                if salt_snapshot!=SALT or hash_snapshot!=HASH:
                    return self.reply(409,{'error':'Credentials changed. Please retry.'})
            try:
                updated=admin_call({
                    'op':'set-password',
                    'password':new,
                    'expected_salt':salt_snapshot.hex(),
                    'expected_hash':hash_snapshot.hex(),
                },timeout=30)
                salt=bytes.fromhex(updated['salt'])
                digest=bytes.fromhex(updated['hash'])
                new_iterations=int(updated['iterations'])
            except Exception as e:
                message=str(e) if isinstance(e,ValueError) else 'Password service unavailable. Please retry.'
                return self.reply(503,{'error':message})
            with auth_lock:
                if salt_snapshot!=SALT or hash_snapshot!=HASH:
                    return self.reply(409,{'error':'Credentials changed. Please sign in again.'})
                SALT,HASH,PBKDF2_ITERATIONS=salt,digest,new_iterations
                sessions.clear()
                failures=0
                blocked_until=0.0
            self.session_cookie='sc_session=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0'
            return self.reply(200,{'ok':True})
        if self.path=='/api/touch': return self.reply(200,{'ok':True})
        if self.path=='/api/logout':
            with auth_lock:
                removed=sessions.pop(sid,None)
                v2.clients.pop(sid,None)
            if removed is not None:
                v2.audit('logout',v2.client(self))
            self.session_cookie='sc_session=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0'
            return self.reply(200,{'ok':True})
        return super().do_POST()

if __name__=='__main__':
    import signal
    httpd=ThreadingHTTPServer(('127.0.0.1',int(os.getenv('PORT','8765'))),AuthHandler)
    worker=threading.Thread(target=sampler,daemon=True)
    worker.start()
    threading.Thread(target=alerts,daemon=True).start()
    def shutdown(signum,frame):
        if not stop_sampling.is_set():
            stop_sampling.set()
            threading.Thread(target=httpd.shutdown,daemon=True).start()
    signal.signal(signal.SIGTERM,shutdown)
    try:
        httpd.serve_forever()
    finally:
        stop_sampling.set()
        httpd.server_close()
        worker.join(timeout=8)
        if not worker.is_alive():
            v2.flush()
