"""Host-only TMS updater. No public port, shell, uploaded scripts or Docker proxy."""
import argparse
import hmac
import json
import os
import platform as machine
import re
import shutil
import socketserver
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path

try:
    from .package import MAX_ARCHIVE, PackageError, validate_package
except ImportError:
    from package import MAX_ARCHIVE, PackageError, validate_package

ACTIVE = {'loading','stopping','backup','switching','checking','rolling_back'}


class UpdateError(ValueError):
    pass


class Updater:
    def __init__(self, deploy, state_dir, key_file, runner=None, project='tusk-management-system',image_repository='tusk-management-system'):
        self.deploy, self.root, self.key_file = Path(deploy).resolve(), Path(state_dir).resolve(), Path(key_file)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state_file = self.root/'state.json'
        self.runner = runner or subprocess.run
        self.project = project
        if not re.fullmatch(r'[a-z0-9][a-z0-9._/-]*',image_repository):
            raise ValueError('Invalid image repository')
        self.image_repository=image_repository
        self.lock = threading.RLock()
        self.uploading = False
        self.state = json.loads(self.state_file.read_text()) if self.state_file.exists() else {'phase':'idle','message':'업데이트 TAR을 선택하세요.'}
        self.cleaning = bool(self.state.get('cleanupPending'))
        self.compose = ['docker','compose','--project-name',self.project,'--project-directory',str(self.deploy),'--env-file',str(self.deploy/'.env'),'-f',str(self.deploy/'compose.yaml')]

    def run(self, args, *, output=None, input_file=None, timeout=300):
        result = self.runner(args, check=True, stdin=input_file, stdout=output if output is not None else subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return result.stdout.decode().strip() if output is None else ''

    def save(self, **changes):
        with self.lock:
            self.state.update(changes)
            temp = self.state_file.with_suffix('.tmp')
            with temp.open('w') as out:
                out.write(json.dumps(self.state, ensure_ascii=False));out.flush();os.fsync(out.fileno())
            os.replace(temp, self.state_file)
            # Per-job metadata survives the next upload replacing state.json.
            ident=self.state.get('jobId')
            job=self.root/str(ident)
            if ident and not job.is_symlink() and job.resolve().parent==self.root and job.is_dir():
                record={k:self.state[k] for k in ('jobId','phase','version','previousVersion','oldImage','newImage') if k in self.state}
                record.update(schema=1,project=self.project,updatedAt=time.time())
                try:
                    pending=job/'job.json.tmp'
                    with pending.open('w') as out:
                        json.dump(record,out);out.flush();os.fsync(out.fileno())
                    os.replace(pending,job/'job.json')
                except OSError:
                    pass

    def status(self):
        with self.lock:
            return {k:self.state.get(k) for k in ('phase','message','jobId','version','previousVersion','notes','cleanup') if k in self.state}

    def authorized(self, key):
        try:
            expected = self.key_file.read_text().strip()
            return len(expected)>=32 and isinstance(key,str) and len(key)<=256 and hmac.compare_digest(expected,key)
        except (OSError, TypeError):
            return False

    def container(self):
        ident = self.run(self.compose+['ps','-a','-q','tms'])
        if not re.fullmatch('[a-f0-9]{12,64}', ident):
            raise UpdateError('실행 중인 TMS 컨테이너를 확인할 수 없습니다.')
        value = json.loads(self.run(['docker','inspect',ident]))[0]
        labels = value['Config'].get('Labels') or {}
        if labels.get('com.docker.compose.project') != self.project or labels.get('com.docker.compose.service') != 'tms':
            raise UpdateError('TMS 이외의 컨테이너는 변경할 수 없습니다.')
        return ident, value

    def current(self):
        _, info = self.container()
        version = self.run(['docker','exec',info['Id'],'python','-c',"from pathlib import Path;print(Path('/app/VERSION').read_text().strip())"])
        from_version = version
        platform = 'linux/' + {'x86_64':'amd64','AMD64':'amd64','aarch64':'arm64','arm64':'arm64'}.get(machine.machine(),'unsupported')
        return from_version, platform, info

    def upload(self, source, length):
        job=None
        with self.lock:
            if self.uploading or self.cleaning or self.state.get('phase') in ACTIVE | {'validating','recovery_failed'}:
                raise UpdateError('다른 업데이트를 처리 중입니다.')
            self.uploading = True
        try:
            if not 0 < length <= MAX_ARCHIVE:
                raise UpdateError('배포 TAR은 1GB 이하여야 합니다.')
            if shutil.disk_usage(self.root).free < length*3+256*1024*1024:
                raise UpdateError('업데이트를 저장할 디스크 공간이 부족합니다.')
            version, platform, _ = self.current()
            ident = str(uuid.uuid4())
            job = self.root/ident;job.mkdir(mode=0o700)
            with self.lock:
                self.state={}
                self.save(phase='validating',message='배포 TAR을 검사하는 중…',jobId=ident,previousVersion=version)
            archive = job/'upload.tar'
            remaining = length
            with archive.open('xb') as out:
                while remaining:
                    chunk = source.read(min(1024*1024,remaining))
                    if not chunk:
                        raise UpdateError('TAR 업로드가 중단되었습니다.')
                    out.write(chunk);remaining-=len(chunk)
            package = validate_package(archive,job/'package',platform,version)
            archive.unlink()
            self.save(phase='ready',message='파일 검사 완료 · 업데이트를 시작할 수 있습니다.',jobId=ident,previousVersion=version,**package)
            return self.status()
        except Exception as exc:
            if self.state.get('phase')=='validating':
                self.save(phase='failed',message=str(exc) if isinstance(exc,(UpdateError,PackageError)) else 'TAR 업로드·검사를 완료하지 못했습니다.')
            raise
        finally:
            if job is not None and self.state.get('phase')=='failed':
                (job/'upload.tar').unlink(missing_ok=True)
            with self.lock:
                self.uploading=False

    def apply(self, ident):
        with self.lock:
            if self.uploading or self.state.get('phase')!='ready' or ident!=self.state.get('jobId'):
                raise UpdateError('검사한 업데이트 TAR을 다시 확인하세요.')
            self.save(phase='loading',message='Docker 이미지를 준비하는 중…')
            threading.Thread(target=self.perform,daemon=True).start()
            return self.status()

    def set_image(self, image):
        env_file = self.deploy/'.env'
        content = env_file.read_text()
        line = 'TMS_IMAGE='+image
        if re.search(r'(?m)^TMS_IMAGE=',content):
            content = re.sub(r'(?m)^TMS_IMAGE=.*$',line,content)
        else:
            content = content.rstrip('\n')+'\n'+line+'\n'
        temp = env_file.with_suffix('.updating')
        temp.write_text(content);os.chmod(temp,0o600);os.replace(temp,env_file)

    def start_tms(self):
        self.run(self.compose+['up','-d','--no-build','--pull','never','--no-deps','--force-recreate','tms'])

    def healthy(self, version, timeout=120):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:
                ident, info = self.container()
                if info['State'].get('Running') and info['State'].get('Health',{}).get('Status')=='healthy':
                    result=self.run(['docker','exec',ident,'python','-c',"import pathlib,urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/',timeout=3).close();print(pathlib.Path('/app/VERSION').read_text().strip())"],timeout=8)
                    if result==version:return True
            except Exception:
                pass
            time.sleep(2)
        return False

    def perform(self):
        job=self.root/self.state['jobId']
        try:
            current, _, info=self.current()
            if current!=self.state['previousVersion']:
                raise UpdateError('검사 후 현재 버전이 변경되었습니다.')
            mounts=[m for m in info.get('Mounts',[]) if m.get('Destination')=='/app/instance' and m.get('Type')=='volume']
            if len(mounts)!=1 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', mounts[0].get('Name','')):
                raise UpdateError('TMS 데이터 볼륨을 확인할 수 없습니다.')
            if '${TMS_IMAGE:-' not in (self.deploy/'compose.yaml').read_text():
                raise UpdateError('최초 업데이트 서비스 설치를 완료해야 합니다.')
            # Preserve immutable image ID, original environment and stopped data.
            (job/'previous.env').write_bytes((self.deploy/'.env').read_bytes())
            os.chmod(job/'previous.env',0o600)
            self.save(oldImage=info['Image'],volume=mounts[0]['Name'])
            self.run(['docker','image','load','-i',str(job/'package'/'tms-image.tar')],timeout=600)
            loaded=json.loads(self.run(['docker','image','inspect',self.state['image']]))[0]
            if loaded.get('Os')+'/'+loaded.get('Architecture')!=self.state['platform']:
                raise UpdateError('불러온 이미지 플랫폼이 일치하지 않습니다.')
            image=loaded['Id']
            self.save(newImage=image)
            self.run(['docker','run','--rm','--network','none','--user','10001:10001','--entrypoint','python',image,'-c',"import pathlib,tempfile;from app import create_app;assert pathlib.Path('/app/VERSION').read_text().strip()=="+repr(self.state['version'])+";d=tempfile.TemporaryDirectory();assert create_app(d.name).test_client().get('/').status_code==200"],timeout=60)
            # Record before stopping so a host restart can recover the old image.
            self.save(phase='stopping',message='진행 중인 웹 요청을 마무리하는 중…',stopped=True)
            self.run(self.compose+['stop','tms'])
            self.save(phase='backup',message='설정·지도·작업 기록을 백업하는 중…')
            with (job/'data.tar.tmp').open('xb') as out:
                self.run(['docker','run','--rm','--network','none','--user','0','--volume',self.state['volume']+':/data:ro','--entrypoint','python',self.state['oldImage'],'-c',"import sys,tarfile;t=tarfile.open(fileobj=sys.stdout.buffer,mode='w|');t.add('/data',arcname='.');t.close()"],output=out)
                out.flush();os.fsync(out.fileno())
            os.replace(job/'data.tar.tmp',job/'data.tar')
            self.save(phase='switching',message='새 버전으로 교체하는 중…',restoreData=True)
            self.set_image(self.state['image'])
            self.start_tms()
            self.save(phase='checking',message='새 버전 정상 실행을 확인하는 중…')
            if not self.healthy(self.state['version']):
                raise UpdateError('새 버전의 정상 실행을 확인하지 못했습니다.')
            with self.lock:
                self.cleaning=True
                self.save(phase='succeeded',message='업데이트가 완료되었습니다.',stopped=False,restoreData=False,cleanupPending=True)
        except Exception:
            if self.state.get('stopped'):
                self.rollback()
            else:
                self.save(phase='failed',message='업데이트 준비에 실패했습니다. 기존 TMS는 유지됩니다.')
        if self.state.get('phase')=='succeeded':
            self.cleanup_after_success()

    def managed_jobs(self):
        result=[]
        for job in self.root.iterdir():
            if job.is_symlink() or not job.is_dir() or job.resolve().parent!=self.root:
                continue
            try:
                metadata=job/'job.json'
                if metadata.is_file() and not metadata.is_symlink():
                    record=json.loads(metadata.read_text())
                    if record.get('schema')!=1 or record.get('project')!=self.project or record.get('jobId')!=job.name:
                        continue
                else:
                    # Recognize archives made by the earlier updater, not arbitrary dirs.
                    if str(uuid.UUID(job.name))!=job.name:
                        continue
                    record={}
                version_file=job/'package'/'VERSION'
                if (job/'package').is_symlink() or version_file.is_symlink() or not version_file.is_file():
                    continue
                version=version_file.read_text().strip()
                if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)',version):
                    continue
                if record.get('version',version)!=version:
                    continue
                result.append((job,version,record))
            except (OSError,ValueError,TypeError):
                continue
        return result

    def cleanup_after_success(self):
        """Best effort only: a cleanup failure must never roll back a healthy app."""
        with self.lock:
            if self.state.get('phase')!='succeeded':
                return
            self.cleaning=True
        report=dict(jobsRemoved=0,backupsRemoved=0,imagesRemoved=0,warnings=0)
        try:
            self.cleanup(report)
        except Exception:
            report['warnings']+=1
        finally:
            try:
                self.save(cleanupPending=False,cleanup=report,message='업데이트가 완료되었습니다.'+(' 일부 오래된 항목의 정리를 보류했습니다.' if report['warnings'] else ' 오래된 백업과 이미지를 정리했습니다.'))
            finally:
                with self.lock:
                    self.cleaning=False

    def cleanup(self,report):
        if self.state.get('phase')!='succeeded':
            return
        current,_,info=self.current()
        if current!=self.state.get('version') or not info.get('State',{}).get('Running'):
            raise UpdateError('실행 중인 버전이 달라 정리를 보류했습니다.')
        keep_versions={current,self.state['previousVersion']}
        keep_images={info['Image'],self.state.get('oldImage'),self.state.get('newImage')}
        jobs=self.managed_jobs()
        current_job=self.root/self.state['jobId']
        previous=[entry for entry in jobs if entry[1]==self.state['previousVersion'] and entry[0]!=current_job]
        previous_job=max(previous,key=lambda e:e[2].get('updatedAt',e[0].stat().st_mtime))[0] if previous else None
        known_images={record.get(field) for _,_,record in jobs for field in ('oldImage','newImage')}
        for job,version,record in jobs:
            if job==current_job:
                continue
            # Never discard unresolved recovery evidence or traverse linked paths.
            if record.get('phase') in ACTIVE | {'recovery_failed'}:
                report['warnings']+=1;continue
            try:
                if job.is_symlink() or job.resolve().parent!=self.root or any(p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()) for p in job.rglob('*')):
                    report['warnings']+=1;continue
                if job==previous_job:
                    # This job installed the previous version, so its data backup
                    # belongs to an older version. The current job holds rollback data.
                    backup_version=record.get('previousVersion')
                    if backup_version not in keep_versions:
                        for name in ('data.tar','data.tar.tmp','previous.env'):
                            path=job/name
                            if path.is_file():path.unlink();report['backupsRemoved']+=1
                else:
                    shutil.rmtree(job);report['jobsRemoved']+=1
            except OSError:
                report['warnings']+=1
        # One failed container inventory means no image deletions at all.
        containers=self.run(['docker','container','ls','--all','--quiet','--no-trunc']).split()
        used=set()
        if any(not re.fullmatch(r'[a-f0-9]{12,64}',ident) for ident in containers):
            raise UpdateError('컨테이너 목록을 확인할 수 없습니다.')
        for start in range(0,len(containers),50):
            rows=json.loads(self.run(['docker','container','inspect',*containers[start:start+50]]))
            if len(rows)!=len(containers[start:start+50]) or any(not isinstance(row.get('Image'),str) for row in rows):
                raise UpdateError('컨테이너 이미지 참조를 확인할 수 없습니다.')
            used.update(row['Image'] for row in rows)
        candidates={ident for ident in known_images if isinstance(ident,str) and re.fullmatch(r'sha256:[0-9a-f]{64}',ident)}
        listing=self.run(['docker','image','ls','--filter','reference='+self.image_repository+':*','--no-trunc','--format','{{json .}}'])
        for line in listing.splitlines():
            row=json.loads(line)
            if row.get('Repository')==self.image_repository and re.fullmatch(r'\d+\.\d+\.\d+',row.get('Tag','')):
                candidates.add(row['ID'])
        for ident in candidates-keep_images-used:
            if not re.fullmatch(r'sha256:[0-9a-f]{64}',ident):
                continue
            try:
                rows=json.loads(self.run(['docker','image','inspect',ident]))
                if len(rows)!=1 or rows[0].get('Id')!=ident:
                    report['warnings']+=1;continue
                tags=rows[0].get('RepoTags') or []
                if any(not re.fullmatch(re.escape(self.image_repository)+r':\d+\.\d+\.\d+',tag) or tag.split(':')[-1] in keep_versions for tag in tags):
                    continue
                # Non-force ID removal also refuses images newly referenced by a
                # container or sharing multiple tags. Never use global prune.
                self.run(['docker','image','rm','--no-prune',ident])
                report['imagesRemoved']+=1
            except Exception:
                report['warnings']+=1

    def rollback(self):
        job=self.root/self.state['jobId']
        self.save(phase='rolling_back',message='이전 버전과 데이터로 복구하는 중…')
        try:
            self.run(self.compose+['stop','tms'])
            if self.state.get('restoreData'):
                if not (job/'data.tar').is_file():
                    raise UpdateError('복구 백업을 찾을 수 없습니다.')
                code="import os,pathlib,shutil,sys,tarfile;p=pathlib.Path('/data');[(x.unlink() if x.is_symlink() or x.is_file() else shutil.rmtree(x)) for x in p.iterdir()];tarfile.open(fileobj=sys.stdin.buffer,mode='r|').extractall('/data',filter='data');os.chown(p,10001,10001);[os.chown(pathlib.Path(root)/name,10001,10001,follow_symlinks=False) for root,dirs,files in os.walk(p,followlinks=False) for name in dirs+files]"
                with (job/'data.tar').open('rb') as src:
                    self.run(['docker','run','--rm','-i','--network','none','--user','0','--volume',self.state['volume']+':/data','--entrypoint','python',self.state['oldImage'],'-c',code],input_file=src)
            env=self.deploy/'.env'
            temp=env.with_suffix('.restore');temp.write_bytes((job/'previous.env').read_bytes());os.chmod(temp,0o600);os.replace(temp,env)
            # Pin the previous immutable image, even if a loaded tag changed.
            self.set_image(self.state['oldImage'])
            self.start_tms()
            if not self.healthy(self.state['previousVersion']):raise UpdateError('이전 버전 실행 확인 실패')
            self.save(phase='rolled_back',message='업데이트에 실패해 이전 버전과 데이터로 복구했습니다.',stopped=False,restoreData=False)
        except Exception:
            self.save(phase='recovery_failed',message='자동 복구를 완료하지 못했습니다. 서버의 TMS 업데이트 서비스를 확인하세요.')

    def recover(self):
        if self.state.get('phase') in ACTIVE | {'validating'}:
            if self.state.get('stopped'):self.rollback()
            else:self.save(phase='failed',message='업데이트 준비가 중단되었습니다. TAR을 다시 선택하세요.')
        elif self.state.get('phase')=='succeeded' and self.state.get('cleanupPending'):
            self.cleanup_after_success()


def handler(updater):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup();self.connection.settimeout(300)
        def log_message(self,*args):pass
        def reply(self,packet,status=200):
            raw=json.dumps(packet,ensure_ascii=False).encode()
            self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def do_GET(self):
            if self.path=='/status':self.reply(updater.status())
            else:self.reply({'error':'지원하지 않는 요청입니다.'},404)
        def do_POST(self):
            if not updater.authorized(self.headers.get('X-TMS-Update-Key','')):
                self.reply({'error':'업데이트 키가 올바르지 않습니다.'},403);return
            try:
                length=int(self.headers.get('Content-Length','0'))
                if self.path=='/authorize' and length==0:packet={'ok':True}
                elif self.path=='/upload':packet=updater.upload(self.rfile,length)
                elif self.path=='/apply' and 0<length<=4096:
                    packet=updater.apply(json.loads(self.rfile.read(length)).get('jobId'))
                else:raise UpdateError('지원하지 않는 요청입니다.')
                self.reply(packet)
            except (UpdateError,PackageError) as exc:self.reply({'error':str(exc)},400)
            except ValueError:self.reply({'error':'업데이트 요청 형식을 확인하세요.'},400)
            except Exception:self.reply({'error':'업데이트 요청을 처리하지 못했습니다. 기존 TMS 상태를 확인하세요.'},500)
    return Handler


def publish_web_key(key_file, directory):
    """Expose only the internal credential to the read-only web socket mount."""
    directory = Path(directory)
    web_key, temporary = directory/'web.key', directory/'web.key.tmp'
    with open(temporary, 'w', opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
        out.write(Path(key_file).read_text())
    os.chown(temporary,0,10001);os.chmod(temporary,0o440);os.replace(temporary,web_key)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--config',required=True);args=parser.parse_args()
    cfg=json.loads(Path(args.config).read_text())
    updater=Updater(cfg['deployDir'],cfg['stateDir'],cfg['keyFile'])
    path=Path('/run/tms-updater/control.sock')
    path.parent.mkdir(mode=0o750,parents=True,exist_ok=True);os.chown(path.parent,0,10001);os.chmod(path.parent,0o750)
    # Runtime-only copy for the unprivileged web proxy; the browser never sees it.
    publish_web_key(updater.key_file, path.parent)
    if path.exists():path.unlink()
    class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):daemon_threads=True
    with Server(str(path),handler(updater)) as server:
        os.chown(path,0,10001);os.chmod(path,0o660)
        threading.Thread(target=updater.recover,daemon=True).start()
        server.serve_forever()


if __name__=='__main__':main()
