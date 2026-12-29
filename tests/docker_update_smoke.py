"""Opt-in real Docker upgrade/rollback test. Uses only its own temporary project."""
import json
import subprocess
import tempfile
import uuid
from pathlib import Path

from updater.agent import Updater


def run(args):
    return subprocess.run(args,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180).stdout.decode().strip()


def main():
    suffix=uuid.uuid4().hex[:10]
    project='tms-updater-smoke-'+suffix
    tags=['tms-updater-smoke:'+suffix+'-good','tms-updater-smoke:'+suffix+'-bad']
    with tempfile.TemporaryDirectory(prefix=project) as directory:
        root=Path(directory);deploy=root/'deploy';deploy.mkdir();state=root/'state'
        (deploy/'.env').write_text('KEEP_CONFIGURATION=yes\n')
        compose='''services:
  tms:
    image: ${TMS_IMAGE:-tusk-management-system:1.2.0}
    stop_grace_period: 3s
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/',timeout=1).close()"]
      interval: 1s
      timeout: 2s
      start_period: 1s
      retries: 2
    volumes:
      - data:/app/instance
volumes:
  data:
'''
        (deploy/'compose.yaml').write_text(compose)
        key=root/'key';key.write_text('test-only-administrator-key-not-for-production')
        agent=Updater(deploy,state,key,project=project)
        health=agent.healthy
        agent.healthy=lambda version:health(version,timeout=12)
        try:
            for tag,version,broken in [(tags[0],'9.0.0',False),(tags[1],'9.1.0',True)]:
                context=root/version;context.mkdir();(context/'VERSION').write_text(version+'\n')
                dockerfile='FROM tusk-management-system:1.2.0\nCOPY VERSION /app/VERSION\n'
                if broken:
                    command="from pathlib import Path;Path('/app/instance/sentinel').write_text('changed by failed version');import time;time.sleep(300)"
                    dockerfile+='CMD '+json.dumps(['python','-c',command])+'\n'
                (context/'Dockerfile').write_text(dockerfile)
                run(['docker','build','--network','none','-t',tag,str(context)])
            agent.start_tms();assert agent.healthy('1.2.0'),'Base fixture did not become healthy'
            ident,_=agent.container()
            run(['docker','exec',ident,'python','-c',"from pathlib import Path;Path('/app/instance/sentinel').write_text('preserved')"])
            for job_id,tag,version,previous,expected in [('good',tags[0],'9.0.0','1.2.0','succeeded'),('bad',tags[1],'9.1.0','9.0.0','rolled_back')]:
                job=state/job_id;(job/'package').mkdir(parents=True)
                run(['docker','image','save','-o',str(job/'package/tms-image.tar'),tag])
                agent.state={};agent.save(phase='loading',jobId=job_id,version=version,previousVersion=previous,image=tag,platform='linux/amd64')
                agent.perform()
                assert agent.state['phase']==expected,agent.status()
                ident,_=agent.container()
                code="from pathlib import Path;p=Path('/app/instance/sentinel');assert p.read_text()=='preserved';p.write_text('preserved')"
                run(['docker','exec',ident,'python','-c',code])
                assert 'KEEP_CONFIGURATION=yes' in (deploy/'.env').read_text()
                print('Real Docker '+expected+': data, writable ownership and configuration verified',flush=True)
        finally:
            if not project.startswith('tms-updater-smoke-'):raise RuntimeError('Unsafe cleanup scope')
            run(agent.compose+['down','--volumes','--remove-orphans'])
            for tag in tags:
                subprocess.run(['docker','image','rm',tag],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)


if __name__=='__main__':main()
