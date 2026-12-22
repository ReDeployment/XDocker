"""Pipe between Playwright and the in-process admin test client. No HTTP listener or live node."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from host_metrics import atomic_json
from test_project_review import NOTES, ProjectReviewTests
import temporary_resources as api


def project(fixture, verb):
    def cli(**body):
        program = Path(__file__).resolve().parents[1]/'scripts/xdocker-resource'
        out = subprocess.check_output([program,'review','--client',fixture.key],input=json.dumps(body).encode(),
                                      env=dict(os.environ,HOME=str(fixture.root)),timeout=10)
        return json.loads(out)
    cases = cli(action='list')['cases']
    c = next(item for item in cases if item['id']==fixture.cid)
    ref = dict(id=c['id'],version=c['version'])
    if verb=='claim':
        return cli(action='claim',**ref)
    if verb in ('all','keep','partial'):
        targets = []
        if verb=='partial':
            info = cli(action='show',id=c['id'])
            targets = [item['id'] for item in info['items'] if item['kind']=='dependency'][:1]
        return cli(action='reply',**ref,verdict=verb,targets=targets,evidence=NOTES)
    if verb=='complete':
        # Use the in-process mocked reference collector for preflight. Only this disposable fixture is removed.
        pre = fixture.run_cli('preflight',target=fixture.root_id)
        assert Path(pre['path'])==fixture.job and fixture.job.is_relative_to(fixture.root)
        fixture.file.unlink()
        fixture.job.rmdir()
        return cli(action='removed',id=c['id'],version=pre['version'],execution=pre['execution'],
                   identity=pre['identity'],target=pre['target'],receipt='fixture-verified',removed_at=int(time.time()))
    raise ValueError('Unknown fixture action')


def main():
    directory = '--directory' in sys.argv
    if directory:
        from test_directory_report import DirectoryTests
        fixture = DirectoryTests()
    else:
        fixture = ProjectReviewTests()
    try:
        fixture.setUp()
        cfg = fixture.root/'.config/xdocker/build-node.json'
        cfg.parent.mkdir(parents=True)
        atomic_json(cfg,dict(state=str(fixture.state),runtime=str(fixture.base)))
        # Coverage is independent of project review. Use a real, empty scheduler schema.
        from workstation import database
        with database(fixture.state,init=True):
            pass
        other = fixture.base/'job.review-sample'
        (other/'source/backend/.cache/go-build').mkdir(parents=True)
        (other/'source/.git').mkdir()
        if not directory:
            for name in ('job.pair-first','job.pair-second'):
                (fixture.base/name).mkdir()
            with fixture.store.connection(write=True) as db:
                db.execute("UPDATE projects SET directory=? WHERE id='beta'",(str(fixture.data/'Beta'),))
        fixture.collect()
        if directory:
            fixture.inspect()
            for n in range(24):
                (fixture.base/('job.browser-%02d'%n)).mkdir()
            fixture.inspect()
        for line in sys.stdin:
            request = json.loads(line)
            if directory and request.get('rescan'):
                fixture.inspect()
                atomic_json(fixture.state/'temporary-state.json',dict(started=0,requested=False))
                data = dict(status=200,json={})
            elif 'tool' in request:
                data = dict(status=200,json=project(fixture,request['tool']))
            elif request.get('readOnly') is not None:
                fixture.app.config['NATIVE_OPERATIONS_ENABLED'] = not request['readOnly']
                data = dict(status=200,json={})
            else:
                path = request['path']
                assert path.split('?')[0] in (api.ROUTE,api.ROUTE+'/history',api.ROUTE+'/reports')
                if 'body' in request:
                    response = fixture.post(path,request['body'])
                    if response.status_code==200 and response.json.get('ids'):
                        fixture.cid = response.json['ids'][0]
                else:
                    response = fixture.client.get(path)
                data = dict(status=response.status_code,json=response.json)
            print(json.dumps(data),flush=True)
    finally:
        fixture.doCleanups()


if __name__=='__main__':
    main()
