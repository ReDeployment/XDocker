"""One tick of a user-owned, independent systemd timer. Never import the active release."""
import argparse
import base64
from contextlib import closing
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'services/admin'))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from host_metrics import private_directory, atomic_json, read_json
from system_updates import guard, read, policy, DEFAULT, ACTIONS, in_window
from workstation_paths import blockers, lock
from xdocker_release import check, verify, unpack, digest, ARCHIVE, LIMIT, REPOSITORY, SHA, IMAGE


def fetch(url, limit):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'XDocker-updater/1'}),timeout=20) as r:
        check(r.geturl().startswith('https://'), '下载来源不安全')
        data = r.read(limit+1)
    check(len(data)<=limit, '下载超出上限')
    return data


def probe(port, path, header, status=200, address='127.0.0.1', host=None):
    with closing(http.client.HTTPConnection(address,port,timeout=3)) as client:
        client.request('GET',path,headers={'Host':host} if host else {})
        response = client.getresponse()
        check(response.status==status and response.getheader(header), '健康检查失败')
        return response.getheader(header)


def replace_file(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


class Updater:
    def __init__(self, profile):
        self.cfg = profile
        check(all(isinstance(profile[k],str) and Path(profile[k]).is_absolute() and
                  Path(profile[k]).resolve()==Path(profile[k]) for k in ('state','store')), '更新目录必须为真实绝对路径')
        self.state = private_directory(Path(profile['state']))
        self.base = private_directory(Path(profile['store']))
        self.folder = private_directory(self.state/'updates')
        self.native = profile['kind']=='native'
        check(profile.get('scope','user') in ('user','system') and self.state.is_absolute() and self.base.is_absolute(), '更新配置不合法')
        check(profile['kind'] in ('native','docker') and self.state!=self.base
              and not self.base.is_relative_to(self.state) and not self.state.is_relative_to(self.base),
              '更新归档与运行状态须分开')
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(profile['publicKey'],validate=True))
        self.link = self.base/'current'
        if self.native:
            check(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.@-]*\.service',profile['unit']), '服务名不合法')
        else:
            self.checkout = Path(profile['checkout'])
            check(self.state==self.checkout/'data/admin' and self.checkout.resolve()==self.checkout, '实例路径不匹配')
            self.env = self.checkout/'services/admin/.env'
        self.journal = self.base/'switch.json'

    def inactive(self):
        check(self.native and self.cfg.get('allowInstall') is True, '主机未授权接管')
        unit = self.cfg['unit']
        check(self.run(*self.systemctl(),'show','-p','LoadState','--value',unit)=='loaded'
              and self.run(*self.systemctl(),'show','-p','ActiveState','--value',unit)=='inactive',
              '请在维护窗口确认原生管理服务已停止')

    def check_original(self, marker, revision):
        checkout = Path(marker['checkout'])
        check(marker==dict(schema=1,checkout=str(checkout)) and checkout.is_absolute()
              and checkout.resolve()==checkout and checkout.is_dir()
              and not self.base.is_relative_to(checkout) and not checkout.is_relative_to(self.base)
              and not self.state.is_relative_to(checkout) and re.fullmatch(SHA,revision),
              '旧版登记或独立目录不符合接管条件')
        git = ('git','--no-optional-locks','-C',str(checkout))
        check(self.run(*git,'rev-parse','HEAD')==revision and
              self.run(*git,'status','--porcelain=v1','-uall')=='', '旧版提交或本地修改需要核实')
        return checkout

    def adopt(self, envelope, blob, revision):
        """Offline first switch. The service unit, legacy checkout and login identity stay operator-owned."""
        self.inactive()
        binding = self.state/'native-runtime.json'
        original = read_json(binding)
        checkout = self.check_original(original,revision)
        target = verify(envelope,self.key)
        check(digest((checkout/'services/admin/requirements.txt').read_bytes())==target['requirements'],
              '新旧依赖不一致，请先核实独立运行环境')
        receipt = self.base/'adoption.json'
        check(not receipt.exists() and not self.journal.exists() and not os.path.lexists(self.link)
              and not (self.folder/'status.json').exists(), '当前实例已有接管记录，请先核对')
        self.stage(envelope,blob)
        station = self.state/'workstation'
        with lock(station):
            check(not blockers(station), '当前有活动任务')
            backup = self.backup()
            current = dict(schema=1,checkout=str(self.link))
            self.inactive()
            check(read_json(binding)==original,'实例登记已变化')
            atomic_json(receipt,dict(original=original,managed=current,revision=revision,
                                     baseline=target['sha'],backup=str(backup)))
            self.link.symlink_to(target['sha'])
            atomic_json(binding,current)
        return backup

    def undo_adoption(self):
        self.inactive()
        receipt = self.base/'adoption.json'
        data = read_json(receipt)
        self.check_original(data['original'],data['revision'])
        binding = self.state/'native-runtime.json'
        check(not self.journal.exists() and not (self.folder/'request.json').exists()
              and not (self.folder/'maintenance').exists() and
              read_json(binding) in (data['managed'],data['original']) and
              data['managed']==dict(schema=1,checkout=str(self.link)), '当前状态不允许撤销接管')
        with lock(self.state/'workstation'):
            check(not blockers(self.state/'workstation'),'当前有活动任务')
            self.inactive()
            atomic_json(binding,data['original'])
        return data['backup']

    def run(self,*args):
        return subprocess.run(args, check=True, timeout=240, cwd=None if self.native else self.checkout,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True).stdout.strip()

    def asset(self,tag,name,limit):
        check(re.fullmatch(r'xdocker-(stable|beta|development)-[0-9]+-'+SHA,tag), '版本号不合法')
        if self.cfg.get('feed'):
            with (Path(self.cfg['feed'])/tag/name).open('rb') as stream:
                data = stream.read(limit+1)
            check(len(data)<=limit, '本地包过大')
            return data
        return fetch(f'https://github.com/{REPOSITORY}/releases/download/{tag}/{name}',limit)

    def discover(self,values,installed):
        if self.cfg.get('feed'):
            tags = [p.name for p in Path(self.cfg['feed']).iterdir()]
        else:
            entries = json.loads(fetch(f'https://api.github.com/repos/{REPOSITORY}/releases?per_page=100',8*1024**2))
            tags = [e['tag_name'] for e in entries if not e['draft']]
        channel = values['channel']
        matches = []
        for tag in tags:
            match = re.fullmatch(r'xdocker-(stable|beta|development)-([0-9]{1,18})-('+SHA+')',tag)
            if match and (match[3]==values['pin'] if channel=='pinned' else match[1]==channel):
                matches.append((int(match[2]),tag))
        if not matches:
            check(channel!='pinned', '未找到已签名的指定版本')
            return None
        seq,tag = max(matches)
        envelope = json.loads(self.asset(tag,'release.json',16384))
        m = verify(envelope,self.key)
        check(m['tag']==tag and (self.native or m['image']), '渠道或镜像不兼容')
        if seq<=installed['sequence'] or m['sha']==installed['sha']:
            check(channel!='pinned' or m['sha']==installed['sha'], '降级仅允许回退至上一版本')
            return None
        check(not self.native or installed['requirements']==m['requirements'], '依赖变化，需人工验证')
        atomic_json(self.base/'candidate.json',envelope)
        return m

    def release(self,sha):
        check(isinstance(sha,str) and re.fullmatch(SHA,sha), '提交不合法')
        m = verify(read_json(self.base/(sha+'.json')),self.key)
        check(m['sha']==sha, '版本记录不匹配')
        return m

    def stage(self,envelope,blob=None):
        m = verify(envelope,self.key)
        sha = m['sha']
        check(shutil.disk_usage(self.base).free>256*1024**2, '更新空间不足')
        if self.native:
            if blob is None:
                blob = self.asset(m['tag'],ARCHIVE,LIMIT)
            path = self.base/sha
            with tempfile.TemporaryDirectory(dir=self.base) as staging:
                tmp = Path(staging)
                unpack(blob,m,tmp)
                if path.exists():
                    self.compare(path,tmp)
                else:
                    os.rename(tmp,path)
            replace_file(self.base/(sha+'.zip'),blob)
        else:
            check(m['image'], '此版本未发布镜像')
            self.run('docker','pull',IMAGE+m['image'])
            self.verify_image(m)
        atomic_json(self.base/(sha+'.json'),envelope)
        return m

    @staticmethod
    def compare(path,tmp):
        check(not path.is_symlink() and path.is_dir(), '版本目录不安全')
        def inventory(root):
            rows = {}
            for p in root.rglob('*'):
                check(not p.is_symlink() and (p.is_file() or p.is_dir()), '版本目录含额外链接')
                if p.is_file():
                    rows[p.relative_to(root)] = digest(p.read_bytes())
            return rows
        check(inventory(path)==inventory(tmp), '版本目录有额外配置或修改，请人工核对')

    def verify_image(self,m):
        revision = self.run('docker','image','inspect','--format',
                            '{{index .Config.Labels "org.opencontainers.image.revision"}}',IMAGE+m['image'])
        check(revision==m['sha'], '镜像提交不匹配')

    def verify_files(self,m):
        if self.native:
            with tempfile.TemporaryDirectory(dir=self.base) as tmp:
                unpack((self.base/(m['sha']+'.zip')).read_bytes(),m,Path(tmp))
                self.compare(self.base/m['sha'],Path(tmp))
        else:
            self.verify_image(m)

    def current(self):
        if self.native:
            check(self.link.is_symlink() and self.link.resolve(strict=True).parent==self.base, '非托管安装')
            sha = self.link.resolve().name
            check(read_json(self.state/'native-runtime.json')['checkout']==str(self.link), '实例登记不符')
        else:
            check(not self.env.is_symlink() and not self.env.stat().st_mode&0o077, '部署配置权限不安全')
            text = self.env.read_text()
            sha, = re.findall('^ADMIN_DEPLOY_REVISION=('+SHA+')$',text,re.M)
            image, = re.findall('^ADMIN_IMAGE=(.*)$',text,re.M)
            check(image==IMAGE+self.release(sha)['image'], '当前部署未锁定镜像摘要')
        return self.release(sha)

    def health(self,sha,plan=None):
        check(probe(self.cfg['port'],'/healthz','X-XDocker-Revision')==sha, '运行版本不符')
        if self.cfg.get('gateway'):
            gateway = self.cfg['gateway']
            address = str(ipaddress.ip_address(gateway['listen']))
            address = {'0.0.0.0':'127.0.0.1','::':'::1'}.get(address,address)
            # The plan marker belongs to nginx's default server, never the Admin virtual host.
            actual = probe(gateway['port'],'/__xdocker_gateway_status','X-XDocker-Plan',204,address)
            check(not plan or actual==plan,'网关配置已变化')
            if gateway.get('host'):
                check(probe(gateway['port'],'/healthz','X-XDocker-Revision',200,address,gateway['host'])==sha,
                      '管理域名未指向目标版本')
            return actual

    def systemctl(self):
        if self.cfg.get('scope','user')=='system':
            return ('systemctl','--no-ask-password')
        return ('systemctl','--user')

    def activate(self,m,plan):
        if self.native:
            temp = self.base/('next-'+os.urandom(8).hex())
            temp.symlink_to(m['sha'])
            os.replace(temp,self.link)
            if self.cfg.get('scope')=='system' and self.cfg.get('sudoRestart') is True:
                # Host-only opt-in for an existing non-interactive systemd authorization.
                self.run('/usr/bin/sudo','-n','/usr/bin/systemctl','--no-ask-password','restart',self.cfg['unit'])
            else:
                self.run(*self.systemctl(),'restart',self.cfg['unit'])
        else:
            text = self.env.read_text()
            for key,value in [('ADMIN_IMAGE',IMAGE+m['image']),('ADMIN_DEPLOY_REVISION',m['sha'])]:
                text,n = re.subn('^'+key+'=.*$',key+'='+value,text,flags=re.M)
                check(n==1,'部署配置异常')
            replace_file(self.env,text.encode())
            self.run('sh','scripts/hosting.sh','compose','up','-d','--no-deps','--no-build',
                     '--pull','never','--wait','--wait-timeout','120','admin')
        for _ in range(30):
            try:
                self.health(m['sha'],plan)
                return
            except (OSError,ValueError,http.client.HTTPException):
                time.sleep(2)
        raise RuntimeError('管理端未能恢复')

    def backup(self):
        path = Path(tempfile.mkdtemp(prefix='before-',dir=self.base))
        for name in ('admin.sqlite3','registry.sqlite3','code-sync/control.sqlite3','workstation/usage.sqlite3','workstation/resources.sqlite3'):
            src = self.state/name
            if src.is_file():
                check(not src.is_symlink(),'数据库路径异常')
                with closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True)) as db:
                    if name=='admin.sqlite3':
                        check(not db.execute("select 1 from jobs where state='running' limit 1").fetchone(),'仍有管理任务')
                    if name=='code-sync/control.sqlite3':
                        check(not db.execute("select 1 from jobs where state in ('queued','running','reconcile-queued') limit 1").fetchone(),'代码同步未完成')
                    if name=='registry.sqlite3':
                        gateway = db.execute('select enabled,http_port,listen from gateway_settings where singleton=1').fetchone()
                        if gateway and gateway[0]:
                            expected = self.cfg.get('gateway',{})
                            check((expected.get('port'),expected.get('listen'))==gateway[1:], '未配置当前网关的复验地址')
                        check(not db.execute("select 1 from native_operations where state='unconfirmed' limit 1").fetchone(),'服务操作尚未确认')
                    with closing(sqlite3.connect(path/src.name)) as target:
                        db.backup(target)
                        check(target.execute('pragma quick_check').fetchone()[0]=='ok','备份异常')
        for src in [self.state/'workstation/environment.json',self.state/'native-runtime.json',
                    self.state/'native-config/root.env' if self.native else self.env]:
            if src.is_file():
                check(not src.is_symlink(),'配置路径异常')
                shutil.copyfile(src,path/src.name)
        return path

    def recover(self):
        info = read_json(self.journal)
        old = self.release(info['previous'])
        self.verify_files(old)
        check(self.cfg.get('allowInstall') is True,'请人工恢复原版本')
        self.activate(old,info['plan'])
        self.journal.unlink()
        (self.folder/'maintenance').unlink(missing_ok=True)

    def switch(self,old,new):
        check(self.cfg.get('allowInstall') is True, '主机未授权安装')
        check(not self.journal.exists(),'上次更新尚未恢复')
        self.verify_files(old)
        self.verify_files(new)
        check(not self.native or old['requirements']==new['requirements'], '需要更新依赖')
        if self.native:
            self.run(*self.systemctl(),'is-active','--quiet',self.cfg['unit'])
        plan = self.health(old['sha'])
        gate = self.folder/'maintenance'
        station = self.state/'workstation'
        with lock(station):
            check(not blockers(station), '仍有工作站任务')
            check(self.current()==old, '当前版本已变更')
            atomic_json(gate,dict(current=old['sha']))
        try:
            backup = self.backup()
            atomic_json(self.journal,dict(previous=old['sha'],target=new['sha'],plan=plan,backup=str(backup)))
            try:
                self.activate(new,plan)
                check(self.current()==new, '切换后部署配置不匹配')
            except Exception:
                self.recover()
                raise
            self.journal.unlink()
        finally:
            if not self.journal.exists():
                gate.unlink(missing_ok=True)

    def tick(self):
        with guard(self.folder,'worker',False):
            if self.journal.exists():
                self.recover()
                self.finish_recovery()
                return
            with guard(self.folder):
                status = read(self.folder/'status.json',{})
                if status.get('busy') or (self.folder/'maintenance').exists():
                    (self.folder/'maintenance').unlink(missing_ok=True)
                    self.finish_recovery()
                    return
                values = policy(read(self.folder/'policy.json',DEFAULT))
                request = read(self.folder/'request.json',{})
                if values['revision']!=status.get('revision'):
                    for key in ('candidate','ready','checked','error','held'):
                        status.pop(key,None)
                status.update(busy=True,revision=values['revision'],installable=self.cfg.get('allowInstall') is True,
                              kind=self.cfg['kind'])
                atomic_json(self.folder/'status.json',status)
            now = int(time.time())
            action = request.get('action','')
            try:
                old = self.current()
                self.health(old['sha'])
                status.update(current=old['sha'],heartbeat=now,installed=old)
                if request:
                    check(action in ACTIONS and request['current']==old['sha'] and request['revision']==values['revision']
                          and 0<=now-request['at']<900,'请求已失效')
                automatic = not request and not status.get('held') and values['mode']!='manual'
                if automatic and now-(status.get('checked') or 0)>=21600:
                    action='check'
                if action=='check':
                    status.update(candidate=None,ready=None,checked=None)
                    candidate = self.discover(values,old)
                    status.update(candidate=candidate,checked=now,ready=None)
                candidate = status.get('candidate')
                if candidate and candidate['sha']==old['sha']:
                    candidate=None
                    status.update(candidate=None,ready=None)
                if automatic and candidate and values['mode'] in ('download','auto') and not status.get('ready'):
                    action='download'
                if action in ('download','install'):
                    envelope = read_json(self.base/'candidate.json')
                    check(candidate and candidate==verify(envelope,self.key) and candidate['sequence']>old['sequence']
                          and (not request or request['target']==candidate['sha']), '候选版本已变化')
                    if action=='download':
                        status['ready']=self.stage(envelope)['sha']
                if (automatic and values['mode']=='auto' and status['installable'] and candidate
                        and status.get('ready')==candidate['sha'] and in_window(values,time.localtime().tm_hour)):
                    action='install'
                if action in ('install','rollback'):
                    target = status['previous'] if action=='rollback' else status['ready']
                    check(target and target!=old['sha'] and (not request or request['target']==target), '目标不匹配')
                    new = self.release(target)
                    if action=='install':
                        check(new==candidate and new['sequence']>old['sequence'], '候选版本失效')
                        check((new['sha']==values['pin'] if values['channel']=='pinned' else
                               new['channel']==values['channel']), '版本渠道已变更')
                    if automatic and blockers(self.state/'workstation'):
                        status['error']='工作站仍有任务，将在维护时段重试'
                        return
                    self.switch(old,new)
                    status.update(previous=old['sha'],current=target,installed=new,candidate=None,ready=None,held=action=='rollback')
                if action:
                    status['error']=''
            except Exception as exc:
                if isinstance(exc, ValueError) and exc.args and isinstance(exc.args[0],str) and exc.args[0][:1].isalpha() and not exc.args[0].isascii():
                    status['error']=str(exc)[:100]
                else:
                    status['error']='更新失败，请核对主机日志、签名及安装状态'
                if action in ('install','rollback'):
                    status['held']=True
                if self.journal.exists():
                    status['error']='回退未完成，已暂停写入，请立即检查主机'
                print('XD_UPDATE_FAILED',type(exc).__name__,file=sys.stderr)
                raise
            finally:
                if action:
                    item = dict(at=now,action=action,current=status.get('current'),error=status.get('error',''))
                    status['history']=[item,*status.get('history',[])[:19]]
                with guard(self.folder):
                    status['busy']=False
                    atomic_json(self.folder/'status.json',status)
                    (self.folder/'request.json').unlink(missing_ok=True)

    def finish_recovery(self):
        old = self.current()
        self.health(old['sha'])
        status = read(self.folder/'status.json',{})
        status.update(busy=False,held=True,current=old['sha'],heartbeat=int(time.time()),
                      error='上次任务中断，请核对当前版本并重新保存策略')
        atomic_json(self.folder/'status.json',status)
        (self.folder/'request.json').unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile',type=Path,required=True)
    parser.add_argument('--bootstrap',type=Path,help='Local signed baseline for a new managed installation')
    parser.add_argument('--adopt-from',help='Explicit full SHA of stopped legacy native checkout, requires --bootstrap')
    parser.add_argument('--undo-adoption',action='store_true',help='Restore only the previous checkout registration while stopped')
    args = parser.parse_args()
    if (args.adopt_from and not args.bootstrap) or (args.undo_adoption and args.bootstrap):
        parser.error('Use --bootstrap DIR --adopt-from SHA or --undo-adoption separately')
    os.umask(0o077)
    check(os.geteuid()!=0 and args.profile.stat().st_uid==os.geteuid(), '使用拥有安装目录的普通账户')
    worker = Updater(read_json(args.profile))
    if args.undo_adoption:
        with guard(worker.folder,'worker',False):
            print(worker.undo_adoption())
        return
    if args.bootstrap:
        with guard(worker.folder,'worker',False):
            check(not os.path.lexists(worker.link) and not (worker.folder/'status.json').exists(), '已有部署')
            envelope = json.loads((args.bootstrap/'release.json').read_bytes())
            if args.adopt_from:
                print(worker.adopt(envelope,(args.bootstrap/ARCHIVE).read_bytes(),args.adopt_from))
                return
            check(not worker.native or not (worker.state/'native-runtime.json').exists(), '已有实例须先安排独立迁移')
            m = worker.stage(envelope,(args.bootstrap/ARCHIVE).read_bytes() if worker.native else None)
            if worker.native:
                worker.link.symlink_to(m['sha'])
        return
    worker.tick()


if __name__=='__main__':
    main()
