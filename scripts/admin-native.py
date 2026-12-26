#!/usr/bin/env python3
"""Run XDocker directly in Python. Application projects keep their own launch commands."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

sys.dont_write_bytecode=True
ROOT=Path(os.path.abspath(__file__)).parents[1]
REAL=ROOT.resolve()
sys.path.insert(0,str(ROOT/'services/admin'))
from native_runtime import initialize,native_trusted_hosts
from host_metrics import collect, read_json


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['init','serve','token','environment'])
    parser.add_argument('--state',required=True)
    parser.add_argument('--port',type=int,default=19081)
    parser.add_argument('--reload',action='store_true',help='Reload Python sources in development; runtime operations remain disabled')
    parser.add_argument('--collect',action='store_true',help='Sample this Linux host outside the reloadable web worker')
    parser.add_argument('--operations',action='store_true',help='Allow explicitly granted native service/gateway operations')
    parser.add_argument('--without-docker',action='store_true',help='Disable Docker reads and collect native processes only')
    parser.add_argument('--admin-domain',default='',help='One exact hostname for accessing Admin through the native gateway')
    parser.add_argument('--workspace-root')
    parser.add_argument('--environment-file',type=Path,help='Local JSON with root and optional paths')
    parser.add_argument('--allow-root',action='append',default=[],help='Additional approved workspace base')
    parser.add_argument('--allow-path',action='append',default=[],metavar='AREA=/path')
    parser.add_argument('--interactive',action='store_true')
    parser.add_argument('--prepare-directories',action='store_true',help='Create missing approved working directories')
    args=parser.parse_args();state=Path(args.state).resolve()
    if args.action in ('init','environment'):
        import workstation_paths as paths
        if sum(bool(x) for x in (args.workspace_root,args.interactive,args.environment_file))>1:
            parser.error('Choose one environment input')
        spec=None
        if args.interactive:
            default=paths.load(state/'workstation').root
            args.workspace_root=input(f'工作站根目录 [{default}] ').strip() or str(default)
        if args.workspace_root:
            spec=dict(root=args.workspace_root,paths={})
        elif args.environment_file:
            spec=json.loads(args.environment_file.read_text())
        if spec is not None:
            paths.resolve(spec)
        if args.action=='environment' and read_json(state/'native-runtime.json').get('checkout')!=str(ROOT):
            parser.error('State checkout mismatch')
        result=initialize(state,ROOT) if args.action=='init' else {}
        env=paths.initialize(state/'workstation',spec,args.allow_root,dict(x.split('=',1) for x in args.allow_path))
        if args.prepare_directories:
            paths.prepare(env)
        print(json.dumps(dict(result,root=str(env.root),paths=env.paths(),revision=env.revision)))
        return
    if args.action=='token':
        if read_json(state/'native-runtime.json')!={'schema':1,'checkout':str(ROOT)}:parser.error('State checkout mismatch')
        print((state/'access-token').read_text().strip());return
    if not 1024<=args.port<=65535:parser.error('Use a non-privileged port between 1024 and 65535')
    if args.reload and args.operations:parser.error('--reload and --operations cannot be combined')
    if args.collect and sys.platform!='linux':parser.error('--collect requires Linux; metrics are not simulated on this host')
    native_trusted_hosts(args.admin_domain)
    if read_json(state/'native-runtime.json')!={'schema':1,'checkout':str(ROOT)}:parser.error('Run init for this checkout first')
    recovery=None
    if args.operations:
        from native_services import ServiceHub
        from gateway_runtime import GatewayRuntime,GatewayRecovery
        recovery=GatewayRecovery(GatewayRuntime(ServiceHub(state)))
    env={**os.environ,'ADMIN_NATIVE_STATE':str(state),'ADMIN_NATIVE_OPERATIONS':'true' if args.operations else 'false',
         'ADMIN_NATIVE_HOSTNAME':args.admin_domain,
         'ADMIN_NATIVE_WITHOUT_DOCKER':'true' if args.without_docker else 'false',
         'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(ROOT/'services/admin')}
    env['ADMIN_NATIVE_ANCHOR']=str(ROOT)
    if (REAL/'REVISION').is_file():
        env['ADMIN_DEPLOY_REVISION']=(REAL/'REVISION').read_text().strip()
    elif (REAL/'.git').exists():
        try:
            env['ADMIN_DEPLOY_REVISION']=subprocess.check_output(
                ['git','-C',str(REAL),'rev-parse','--verify','HEAD'],timeout=3,text=True).strip()
        except (OSError,subprocess.SubprocessError):
            pass
    from code_sync import CodeSync,CodeSyncWorker
    sync_worker=CodeSyncWorker(CodeSync(state,operations=args.operations));sync_worker.start()
    command=[sys.executable,'-m','gunicorn','--config','python:native_gunicorn','--bind',f'127.0.0.1:{args.port}','--workers','1','--threads','4','--timeout','30']
    if args.reload:command+=['--reload']
    command+=['native_runtime:create_native_app()']
    child=subprocess.Popen(command,cwd=ROOT/'services/admin',env=env)
    stopping=threading.Event()
    from repository_activity import ActivityMonitor
    activity_worker=threading.Thread(target=ActivityMonitor(sync_worker.hub).run,args=(stopping,),daemon=True)
    activity_worker.start()
    def sampler():
        while not stopping.is_set():
            try:collect(state/'host-metrics',include_docker=not args.without_docker)
            except (OSError,ValueError):print('XD_METRICS_COLLECTION_FAILED',file=sys.stderr,flush=True)
            stopping.wait(15)
    worker=threading.Thread(target=sampler,daemon=True) if args.collect else None
    if worker:worker.start()
    from workstation_monitor import watch
    monitor=threading.Thread(target=watch,args=(state/'workstation',stopping,not args.without_docker),
                             daemon=True) if args.collect else None
    if monitor:monitor.start()
    from temporary_resources import watch as watch_temporary
    inventory=threading.Thread(target=watch_temporary,args=(state/'workstation',stopping,not args.without_docker,args.operations),
                               daemon=True) if args.collect else None
    if inventory:inventory.start()
    from temporary_watch import watch as watch_changes
    changes=threading.Thread(target=watch_changes,args=(state/'workstation',stopping),
                             daemon=True) if args.collect else None
    if changes:changes.start()
    def shutdown(*unused):
        stopping.set()
        sync_worker.stopping.set()
        if child.poll() is None:child.terminate()
    signal.signal(signal.SIGTERM,shutdown);signal.signal(signal.SIGINT,shutdown)
    gateway_worker=threading.Thread(target=recovery.run,args=(stopping,),daemon=True) if recovery else None
    if gateway_worker:gateway_worker.start()
    print(f'XDocker native: http://127.0.0.1:{args.port}/#service-hub; metrics={args.collect}, operations={args.operations}',flush=True)
    try:code=child.wait()
    finally:
        shutdown()
        sync_worker.close()
        activity_worker.join(timeout=2)
        if worker:worker.join(timeout=2)
        if monitor:monitor.join(timeout=3)
        if inventory:inventory.join(timeout=4)
        if changes:changes.join(timeout=2)
        if gateway_worker:gateway_worker.join(timeout=2)
    raise SystemExit(code)


if __name__=='__main__':main()
