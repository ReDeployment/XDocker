"""Disposable monitoring reports + real Admin, no host/process/Docker access."""
import json
import time
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'services/admin'),str(ROOT/'tests')]
from werkzeug.serving import make_server, WSGIRequestHandler
from app import create_app
from host_metrics import atomic_json, private_directory, write_history
from test_admin import FakeDocker
from test_resource_monitor import sample_report
from test_gpu_metrics import gpu_fixture
from test_storage_metrics import storage_fixture


def main():
    class Quiet(WSGIRequestHandler):
        def log(self,*args,**kwargs):pass
    with tempfile.TemporaryDirectory(prefix='xdocker-resource-browser-') as raw:
        root=Path(raw).resolve();state=private_directory(root/'state');config=root/'config';(config/'sites').mkdir(parents=True)
        (config/'root.env').write_text('ENABLED_SITES=""\nENABLED_SERVICES="admin"\n')
        (config/'certificates.json').write_text('{"certificates":[]}')
        token='fixture-resource-only-'+'x'*40;(state/'access-token').write_text(token);(state/'access-token').chmod(0o600)
        metrics=private_directory(root/'metrics');report=sample_report();report['gpu']=gpu_fixture();report['storage']=storage_fixture();atomic_json(metrics/'report.json',report);write_history(metrics,report)
        docker=FakeDocker();app=create_app({'TESTING':True,'STATE':str(state),'CONFIG':str(config),
            'REPORTS':str(root/'reports'),'HOST_METRICS':str(metrics)},docker)
        # Real authenticated API, isolated files and no running scheduler.
        app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
        source=private_directory(state/'source-protection')
        stamp=int(time.time())
        project=dict(dir='/fixture/home/project',branch='main',head='1'*40,remote=False,changed=2,ahead=1)
        rec=dict(at=stamp,finished=stamp,free=10**12,count=12,status='complete',disk='backup1',
                 snapshots={'source':'a'*64,'private':'b'*64},paths=[project['dir']])
        drill=dict(at=stamp, disk='backup1', snapshots={'source':'c'*64,'private':'d'*64},
                   paths=[project['dir']],archive='/fixture/proof',repositories=1,files=12,directories=1,
                   comparison=dict(at=stamp,changed=1,added=0,absent=0,unknown=0,compared=1,unmatched=0,
                                   examples=[['changed','/fixture/home/project/edited<script>.py']]))
        from source_scope import evaluate, DEFAULT
        items=[['test<script>.go',12,'code'],['logs/a.log',2,'log'],['.env',10,'private']]
        project.update(category='project',totals=evaluate(items,DEFAULT,[]))
        second=dict(project,dir='/fixture/artifacts/local/second',category='copy')
        projects=[project,second]+[dict(project,dir=f'/fixture/releases/case-{i}/source',category='tree',
                                      common='/fixture/app/.git') for i in range(15)]
        atomic_json(source/'catalog.json',dict(id='abc',items={p['dir']:items for p in projects}))
        atomic_json(source/'business-inventory.json',dict(checked=stamp,rows=[dict(name='sample-pg',kind='PostgreSQL',state='running',evidence='待核对')]))
        atomic_json(source/'report.json',dict(catalog='abc',scanned=stamp,heartbeat=stamp,enabled=True,
                    projects=projects,missing=[],latest={'backup1':rec},history=[rec],drills=[drill],errors={}))
        server=make_server('127.0.0.1',0,app,threaded=True,request_handler=Quiet)
        print(json.dumps({'url':f'http://127.0.0.1:{server.server_port}/#resources','fixture_token':token}),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:
            server.server_close()
            for name in ('release_scheduler','github_watch'):
                if app.extensions.get(name): app.extensions[name].close()
        assert all(method=='GET' for method,_,_ in docker.calls),'Monitor granted runtime mutation'


if __name__=='__main__':main()
