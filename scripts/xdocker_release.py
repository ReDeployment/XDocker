"""Build or verify a bounded, signed, config-free XDocker release from a fixed commit."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SHA = r'[0-9a-f]{40}'
HASH = r'[0-9a-f]{64}'
REPOSITORY = 'ReDeployment/XDocker'
IMAGE = 'ghcr.io/redeployment/xdocker-admin@'
ARCHIVE = 'xdocker-native.zip'
LIMIT = 32*1024*1024
REQ = 'services/admin/requirements.txt'
REQUIRED = {REQ, 'scripts/admin-native.py','services/admin/app.py','services/admin/static/index.html',
            'services/admin/native_runtime.py','services/admin/native_gunicorn.py','scripts/workstation-run.py'}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def runtime(name):
    return bool(re.fullmatch(r'(services/admin/([a-zA-Z0-9_-]+\.py|requirements\.txt|static/[\w.-]+\.(js|css|html|svg|png|woff2))'
                             r'|scripts/([\w-]+\.py|xdocker-build|xdocker-resource|[\w-]+\.sh))',name))


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(',',':'),allow_nan=False).encode()


def validate(m):
    check(isinstance(m,dict) and isinstance(m.get('summary',''),str) and len(m.get('summary',''))<=500
          and (not m.get('summary') or m['summary'].isprintable()), '版本说明格式无效')
    check(set(m)-{'summary'}=={'schema','repo','tag','sha','sequence','channel','archive','requirements','image','compatibility'}
          and m['schema']==1 and m['repo']==REPOSITORY and m['compatibility']=='admin-v1-no-migration'
          and type(m['sequence']) is int and m['sequence']>0
          and m['channel'] in ('stable','beta','development') and re.fullmatch(SHA,m['sha'])
          and m['tag']==f"xdocker-{m['channel']}-{m['sequence']}-{m['sha']}"
          and re.fullmatch(HASH,m['archive']) and re.fullmatch(HASH,m['requirements'])
          and (m['image']=='' or re.fullmatch('sha256:'+HASH,m['image'])), '版本清单不兼容')
    return m


def verify(envelope, key):
    data = envelope['manifest']
    key.verify(base64.b64decode(envelope['signature'],validate=True),canonical(data))
    return validate(data)


def unpack(blob, m, dest):
    check(len(blob)<=LIMIT and digest(blob)==m['archive'], '安装包校验失败')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        entries = archive.infolist()
        names = {e.filename for e in entries}
        check(len(entries)==len(names)<=2000 and REQUIRED<=names and all(runtime(n) for n in names)
              and sum(e.file_size for e in entries)<=LIMIT, '安装包文件不符合范围')
        check(digest(archive.read(REQ))==m['requirements'], '依赖清单不一致')
        for entry in entries:
            path = dest/entry.filename
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with path.open('xb') as out:
                out.write(archive.read(entry))
            path.chmod(0o700 if entry.external_attr >> 16 & 0o111 else 0o600)
    (dest/'REVISION').write_text(m['sha']+'\n')


def package(sha, channel, sequence, image, key, out, summary=''):
    check(re.fullmatch(SHA,sha), '必须固定完整提交')
    def git(*args):
        return subprocess.check_output(['git',*args])
    check(git('rev-parse','--verify',sha+'^{commit}').decode().strip()==sha, '签名来源不匹配')
    blob = io.BytesIO()
    with zipfile.ZipFile(blob,'w') as archive:
        for line in git('ls-tree','-r',sha,'services/admin','scripts').decode().splitlines():
            meta,name = line.split('\t',1)
            if runtime(name):
                mode,kind,oid = meta.split()
                check(kind=='blob' and mode in ('100644','100755'), '安装包不允许链接')
                info = zipfile.ZipInfo(name)
                info.external_attr = int(mode,8)<<16
                archive.writestr(info,git('cat-file','blob',oid),compress_type=zipfile.ZIP_DEFLATED)
        check(REQUIRED<=set(archive.namelist()), '管理端运行文件不完整')
    check(len(blob.getvalue())<=LIMIT, '安装包过大')
    m = validate(dict(schema=1,repo=REPOSITORY,tag=f'xdocker-{channel}-{sequence}-{sha}',
                      sha=sha,channel=channel,sequence=sequence,image=image,archive=digest(blob.getvalue()),
                      requirements=digest(git('show',sha+':'+REQ)),compatibility='admin-v1-no-migration'))
    if summary:
        m = validate(dict(m,summary=summary))
    signature = base64.b64encode(key.sign(canonical(m))).decode()
    out.mkdir(mode=0o700)
    (out/ARCHIVE).write_bytes(blob.getvalue())
    (out/'release.json').write_bytes(canonical(dict(manifest=m,signature=signature)))
    print(m['tag'])


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--sha',required=True)
    parser.add_argument('--channel',required=True)
    parser.add_argument('--sequence',type=int,required=True)
    parser.add_argument('--image',default='')
    parser.add_argument('--summary',default='',help='Reviewed single-line release notes, signed with the manifest')
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    secret = os.environ.pop('XDOCKER_SIGNING_KEY')
    check(subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==args.sha, '签名来源不匹配')
    package(**vars(args), key=Ed25519PrivateKey.from_private_bytes(base64.b64decode(secret,validate=True)))
