import base64
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import monitor
import features
import upgrade


def metric(t,cpu=20,used=1):
    return dict(t=t,cpu=cpu,ram=30,disk=40,disk_used=used,disk_free=10,
                hostname='test',uptime=100)


class Monitoring(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.v=features.Features(self.root,ROOT,Mock())
        self.db=self.v.db

    def test_retention_and_stats(self):
        now=time.time()
        self.db.record([metric(now-31*86400)])
        self.db.record([metric(now,10),metric(now,40)])
        self.db.record([metric(now-120,70)])
        reopened=monitor.Store(self.db.path)
        self.assertEqual(reopened.history(24)['stats']['cpu'],[10,40,70])
        with reopened.db() as db:
            self.assertEqual(db.execute('select count(*) from samples').fetchone()[0],2)
        with self.assertRaises(ValueError):
            reopened.history(10000)

    def test_trend(self):
        self.assertIsNone(self.db.forecast(10)['days'])
        for i in range(50):
            self.db.record([metric(time.time()-(50-i)*3600,used=1+i/24)])
        self.assertAlmostEqual(self.db.forecast(10)['days'],10,places=3)

    def test_preferences(self):
        for bad in [dict(cpu_limit=101),dict(hour='33:32'),dict(ttl=1),dict(daily=1)]:
            with self.assertRaises(ValueError):
                monitor.preferences(bad)

    def test_alert_dedup_recovery_and_daily(self):
        sent=[]
        self.v.prefs.update(daily=True,hour='00:00')
        now=time.time()
        state={}
        for i,cpu in enumerate([99,98,76,72,72]):
            self.v.evaluate(dict(token='test',uid='1'),metric(now,cpu),
                            lambda c,msg,url:sent.append(msg),now+70*i,state)
        self.assertEqual(len(sent),3)
        self.assertIn('Daily report',sent[1])
        self.assertIn('Recovered',sent[2])

    def test_telegram_routes_and_recoveries(self):
        base='https://panel.example.org:28421/Abcd123456/'
        self.v.admin.return_value={'url':base}
        self.v.prefs.update(panel_link=True,daily=True,hour='00:00',login=True,failed=True,logout=True)
        self.v.ssl_days=3
        self.db.put('boot','older')
        self.db.put('main_version',{'tag':'99.0.0'})
        self.v.todo.extend([('login','one'),('logout','one'),('login','two'),('failed','three')])
        now=time.time()
        sent=[]
        def deliver(c,message,button):
            self.assertNotIn(base,message)
            self.assertTrue(button['text'])
            sent.append(button['url'])
        last={}
        cfg=dict(token='fake',uid='1')
        self.v.evaluate(cfg,dict(metric(now,95),ram=99,disk=90),deliver,now,last)
        resources=['history?metric=cpu','history?metric=ram','storage','access']
        routes=['home','home','home','security']+resources+['home']
        self.assertEqual(sent,[base+'#'+r for r in routes]+[features.REPO,base+'#history?hours=24'])
        self.v.ssl_days=30
        sent.clear()
        self.v.evaluate(cfg,metric(now+70),deliver,now+70,last)
        self.assertEqual(sent,[base+'#'+r for r in resources])
        self.assertEqual(self.v.notification_button('version','v2.5.0')['url'],
                         features.REPO+'/releases/tag/v2.5.0')

    def test_telegram_privacy_and_changed_address(self):
        self.assertTrue(monitor.preferences({'login':True})['logout'])
        self.assertFalse(monitor.preferences({'login':True,'logout':False})['logout'])
        for key in features.ACTIONS:
            button=self.v.notification_button(key)
            self.assertTrue(button['url'].startswith(features.REPO+'/blob/main/V2.md#'))
        self.v.admin.assert_not_called()
        self.v.prefs['panel_link']=True
        for port in (22222,33333):
            base=f'https://panel.example.org:{port}/Abcd123456/'
            self.v.admin.return_value={'url':base}
            self.assertEqual(self.v.notification_button('test')['url'],base+'#alerts')
        self.v.admin.return_value={'url':base+'?handoff=secret'}
        self.assertTrue(self.v.notification_button('login')['url'].endswith('#sessions'))
        self.v.admin.side_effect=TimeoutError()
        self.assertTrue(self.v.notification_button('cpu')['url'].endswith('#cpu'))

    def test_scan_skips_links(self):
        (self.root/'file').write_bytes(b'x'*8192)
        (self.root/'link').symlink_to('/')
        result=monitor.scan(str(self.root))
        self.assertFalse(result['truncated'])
        self.assertTrue(all(Path(p).parent==self.root for n,p in result['files']))

    def test_totp_vector_and_replay(self):
        secret=base64.b32encode(b'12345678901234567890').decode()
        self.assertEqual(features.totp(secret,1),'287082')
        factor=dict(secret=secret,codes=[])
        with patch('features.time.time',return_value=59):
            self.assertTrue(features.consume(factor,'287082'))
            self.assertFalse(features.consume(factor,'287082'))

    def test_version(self):
        self.assertTrue(monitor.newer('v2.0.0','2.0.0-dev'))
        self.assertFalse(monitor.newer('1.9.9','2.0.0'))
        with self.assertRaises(ValueError):
            upgrade.validate('not-a-tag')

    def test_signed_update_leaves_no_backup(self):
        for name in upgrade.FILES:
            (self.root/name).write_text('old')
        def stage(tag,folder):
            for name in upgrade.FILES:
                (folder/name).write_text('new')
        before=set(self.root.iterdir())
        with patch.object(upgrade,'APP',self.root),patch.object(upgrade,'validate'),patch.object(upgrade,'stage',stage),patch.object(upgrade,'status'),patch.object(upgrade,'restart'):
            self.assertEqual(upgrade.main('2.0.1'),0)
        self.assertEqual(set(self.root.iterdir()),before)
        for name in upgrade.FILES:
            self.assertEqual((self.root/name).read_text(),'new')

    def test_rollback(self):
        for name in upgrade.FILES:
            (self.root/name).write_text('old')
        def stage(tag,folder):
            for name in upgrade.FILES:
                (folder/name).write_text('new')
        with patch.object(upgrade,'APP',self.root),patch.object(upgrade,'validate'),patch.object(upgrade,'stage',stage),patch.object(upgrade,'status'),patch.object(upgrade,'restart',side_effect=[RuntimeError(),None]) as restart:
            self.assertEqual(upgrade.main('2.0.1'),1)
            self.assertEqual(restart.call_count,2)
            for name in upgrade.FILES:
                self.assertEqual((self.root/name).read_text(),'old')


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        salt=os.urandom(16)
        digest=hashlib.pbkdf2_hmac('sha256',b'test',salt,1000)
        Path(cls.tmp.name,'password-v2.json').write_text(json.dumps(dict(salt=salt.hex(),hash=digest.hex())))
        import importlib.util
        spec=importlib.util.spec_from_file_location('testpanel',ROOT/'server.py')
        module=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,SERVERCORE_STATE_DIR=cls.tmp.name),patch('socket.getaddrinfo',side_effect=OSError):
            spec.loader.exec_module(module)
        cls.panel=module
        with patch.object(module, 'readcpu', side_effect=[(100,50),(200,100)]):
            module.sample()
            assert not module.current
            module.sample()
        cls.http=module.ThreadingHTTPServer(('127.0.0.1',0),module.AuthHandler)
        threading.Thread(target=cls.http.serve_forever,daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.tmp.cleanup()

    def call(self,path,data=None,cookie='',status=200):
        c=http.client.HTTPConnection(*self.http.server_address,timeout=4)
        c.request('POST' if data is not None else 'GET',path,
                  json.dumps(data) if data is not None else None,
                  headers={'Cookie':cookie,'X-ServerCore':'1','Content-Type':'application/json'})
        r=c.getresponse()
        body=r.read()
        c.close()
        self.assertEqual(r.status,status,body[:150])
        if path=='/api/login' and status==200:
            return r.getheader('Set-Cookie').split(';')[0]
        if path.startswith('/api/'):
            return json.loads(body)
        return body

    def test_notification_request_limits(self):
        sid=self.call('/api/login',dict(password='test'))
        with patch.object(self.panel,'send') as send:
            for body in ([], {'text':'x'*4096}):
                self.call('/api/test',body,sid,status=400)
            send.assert_not_called()
        self.call('/api/logout',{},sid)

    def test_telegram_inline_keyboard_and_sign_out(self):
        from io import BytesIO
        v=self.panel.v2
        base='https://panel.example.org:24444/Abcd123456/'
        messages=[]
        def telegram(req,timeout):
            messages.append(json.loads(req.data))
            return BytesIO(b'{"ok":true}')
        config=dict(token='fake',uid='1')
        with patch.dict(v.prefs,panel_link=True,login=True,logout=True), \
             patch.object(v,'admin',return_value={'url':base}), \
             patch.object(self.panel,'config',return_value=config), \
             patch('urllib.request.urlopen',side_effect=telegram):
            sid=self.call('/api/login',dict(password='test'))
            self.call('/api/test',{},sid)
            self.call('/api/logout',{},sid)
            self.call('/api/logout',{},sid,status=401)
            self.assertEqual(v.db.events(True)[0]['kind'],'logout')
            v.evaluate(config,metric(time.time()),self.panel.send,time.time(),{})
        self.assertEqual(len(messages),3)
        for payload,fragment in zip(messages,['alerts','home','home']):
            keys=payload['reply_markup']['inline_keyboard']
            self.assertEqual(len(keys),1)
            self.assertEqual(len(keys[0]),1)
            self.assertEqual(keys[0][0]['url'],base+'#'+fragment)
            self.assertNotIn(base,payload['text'])

    def test_live_window(self):
        panel=self.panel
        self.call('/api/status?live=1',status=401)
        session=self.call('/api/login',dict(password='test'))
        now=time.time()
        rows=[metric(now-i) for i in range(3600,-1,-2)]
        with patch.object(panel,'history',rows),patch.object(panel,'current',rows[-1]):
            live=self.call('/api/status?live=1',cookie=session)
            self.assertEqual(live['window'],120)
            self.assertEqual(live['history'],rows[-61:])
            self.assertEqual(len(self.call('/api/status',cookie=session)['history']),1801)

    def test_explore_auth_and_validation(self):
        path='/api/v2/explore?metric=cpu&hours=1'
        self.call(path,status=401)
        sid=self.call('/api/login',dict(password='test'))
        self.assertIn('minutes',self.call(path,cookie=sid))
        self.call('/api/v2/explore?metric=invalid',cookie=sid,status=400)
        self.call('/api/v2/explore?metric=rx&hours=999',cookie=sid,status=400)

    def test_sampling_interval(self):
        panel=self.panel
        with patch.object(panel,'sample'),patch.object(panel.time,'monotonic',side_effect=[0,.1]),patch.object(panel.stop_sampling,'wait',side_effect=StopIteration) as sleep:
            with self.assertRaises(StopIteration):
                panel.sampler()
            sleep.assert_called_once_with(1.9)

    def test_login_footer(self):
        page=self.call('/').decode()
        footer=page.split('<footer class="foot">')[1].split('</footer>')[0]
        self.assertIn('v'+(ROOT/'VERSION').read_text().strip(),footer)
        self.assertNotIn('__SERVERCORE_VERSION__',page)
        for link in ('https://github.com/Amiri04NG/servercore','https://t.me/Amiri04Bot'):
            self.assertIn(f'href="{link}" target="_blank" rel="noopener noreferrer"',footer)
        self.assertEqual(footer.count('<svg'),3)
        self.assertIn('</svg>Telegram</a>',footer)
        self.assertIn('</svg>GitHub</a>',footer)

    def test_protected_panel(self):
        self.call('/api/v2/history',status=401)
        self.assertNotIn(b'id="legacyCode"',self.call('/'))
        session=self.call('/api/login',dict(password='test'))
        other=self.call('/api/login',dict(password='test'))
        self.assertIn(b'chart',self.call('/',cookie=session))
        self.assertIn(b'changePassword',self.call('/settings',cookie=session))
        for route in ['status','v2/history?hours=720','v2/storage','v2/security','v2/preferences','v2/updates']:
            self.call('/api/'+route,cookie=session)
        self.call('/api/v2/factor',dict(password='test',action='start'),session,status=400)
        self.call('/api/v2/revoke',dict(password='test'),session)
        self.call('/api/v2/security',cookie=other,status=401)
        self.panel.v2.db.put('factor',dict(secret=base64.b32encode(os.urandom(20)).decode(),
                                             codes=[features.code_hash('one'),features.code_hash('two')]))
        self.assertIn(b'id="legacyCode"',self.call('/'))
        self.call('/api/login',dict(password='test',retire=True),status=401)
        self.call('/api/login',dict(password='test',code='one'))
        self.call('/api/login',dict(password='test',code='one',retire=True),status=401)
        self.call('/api/login',dict(password='test',code='two',retire=True))
        self.assertNotIn(b'id="legacyCode"',self.call('/'))
        self.call('/api/login',dict(password='test'))

    def test_allowed_addresses(self):
        for host in ('panel.example.org','8.8.8.8'):
            self.assertTrue(self.panel.valid_access_host(host))
        for host in ('127.0.0.1','10.1.1.1','224.1.1.1','wrong:443','https://panel.example.org','bad/path'):
            self.assertFalse(self.panel.valid_access_host(host))

    def test_password_change_invalidates_all_sessions(self):
        panel=self.panel
        original=panel.SALT,panel.HASH,panel.PBKDF2_ITERATIONS
        first=self.call('/api/login',dict(password='test'))
        second=self.call('/api/login',dict(password='test'))
        salt=os.urandom(16)
        pw='Test'+os.urandom(10).hex()+'!1'
        result=dict(salt=salt.hex(),hash=hashlib.pbkdf2_hmac('sha256',pw.encode(),salt,1000).hex(),iterations=1000)
        try:
            with patch.object(panel,'admin_call',return_value=result):
                self.call('/api/change-password',dict(current='test',password=pw),first)
                for cookie in [first,second]:
                    self.call('/api/v2/security',cookie=cookie,status=401)
                self.call('/api/login',dict(password=pw))
        finally:
            panel.SALT,panel.HASH,panel.PBKDF2_ITERATIONS=original
            panel.sessions.clear()
