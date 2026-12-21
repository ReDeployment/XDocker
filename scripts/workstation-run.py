#!/usr/bin/env python3
"""Run the caller's foreground command locally with the shared XDocker budget."""
import argparse
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import uuid

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'services/admin'))
from workstation import CGROOT, Job, KINDS, enabled
from build_config import authorize
sys.path.insert(0,str(REPO/'scripts'))
import workstation_resources


def check_scope(key):
    group = Path('/proc/self/cgroup').read_text().strip().split('::')[-1]
    if not group.endswith('/xdockerwork.slice/xdjob-'+key+'.scope'):
        raise RuntimeError('未进入调度控制组')
    parent = (CGROOT/group.lstrip('/')).parent
    quota, period = (parent/'cpu.max').read_text().split()
    memory = (parent/'memory.max').read_text().strip()
    if (memory == 'max' or int(memory) > 32*1024**3 or quota == 'max'
            or int(quota)*100 > 70*int(period)*(os.cpu_count() or 1)):
        raise RuntimeError('开发任务总预算未生效')
    return group


def run(args, command):
    scope = check_scope(args.entered)
    # Evaluate once, before registering. A waiting job must not be re-authorized on every poll.
    wait = authorize(args.state, args.project, args.kind, args.wait, direct=not args.snapshot)
    if wait < args.wait:
        print(f'[XDocker] 排队上限已缩短为 {wait} 秒', file=sys.stderr, flush=True)
    job = Job(args.state,args.project,args.source,args.kind,scope,args.entered)
    cancelled = 0
    child = None
    code, message = 125, '调度中断'

    def cancel(sig, frame):
        nonlocal cancelled
        cancelled = sig
        if child is not None:
            child.send_signal(sig)

    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
        signal.signal(sig,cancel)
    try:
        deadline = time.monotonic()+wait
        previous = ''
        while not cancelled:
            reason = job.acquire()
            if not reason:
                break
            if reason != previous:
                print('[XDocker]',job.key[:10],reason,file=sys.stderr,flush=True)
                previous = reason
            if time.monotonic() >= deadline:
                code,message = 124,'排队超时'
                return code
            time.sleep(1)
        if cancelled:
            code,message = 128+cancelled,'排队取消'
            return code
        env = dict(os.environ, XDOCKER_JOB_ID=job.key,
                   XDOCKER_RESOURCE_CLI=str(REPO/'scripts/xdocker-resource'))
        if args.kind != 'backup':
            env['GOMAXPROCS']='4'
            env['GOFLAGS']=(env.get('GOFLAGS','')+' -p=4').strip()
        print('[XDocker]',job.key[:10],args.project,args.kind,'开始',file=sys.stderr,flush=True)
        try:
            observer = workstation_resources.observe(args.state, scope, job.key, args.project, args.snapshot)
            child = subprocess.Popen(command,env=env)
        except OSError:
            code,message = 127,'无法启动命令'
            return code
        if cancelled:
            child.send_signal(cancelled)
        code = workstation_resources.wait(child, observer)
        message = '执行中断' if cancelled or code<0 else ''
        return 128-code if code < 0 else code
    finally:
        job.finish(code,message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',required=True)
    parser.add_argument('--kind',required=True,choices=KINDS)
    parser.add_argument('--source',default='ssh')
    parser.add_argument('--wait',type=int,default=1800,help='maximum seconds in queue')
    parser.add_argument('--state',type=Path,default=REPO/'data/native-admin/workstation')
    parser.add_argument('--snapshot', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--entered',help=argparse.SUPPRESS)
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1]==['--'] else args.command
    if not command or args.wait < 0:
        parser.error('请指定命令及非负等待时间')
    if not enabled(args.state):
        parser.error('工作站未启用，未执行命令')
    if args.entered:
        return run(args,command)
    if os.getenv('XDOCKER_JOB_ID') or '/xdockerwork.slice/xdjob-' in Path('/proc/self/cgroup').read_text():
        parser.error('已有任务预算，禁止嵌套排队')
    key = uuid.uuid4().hex
    os.execvp('systemd-run',['systemd-run','--user','--scope','--quiet','--slice=xdockerwork.slice',
              '--unit=xdjob-'+key+'.scope','--',sys.executable,'-IB',str(Path(__file__).resolve()),
              '--entered',key,*sys.argv[1:]])


if __name__=='__main__':
    try:
        sys.exit(main())
    except (RuntimeError,OSError,ValueError,sqlite3.Error,TypeError) as exc:
        print('[XDocker]',exc,file=sys.stderr)
        sys.exit(125)
