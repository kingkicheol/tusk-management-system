"""Opt-in retention test using isolated images/containers only."""
import json
import subprocess
import tempfile
import uuid
from pathlib import Path

from updater.agent import Updater


def run(args):
    return subprocess.run(args,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180).stdout.decode().strip()


def main():
    suffix=uuid.uuid4().hex[:10];project='tms-retention-smoke-'+suffix
    repo=project;other='unrelated-retention-fixture-'+suffix+':stable';stopped=project+'-other-stopped'
    versions=['1.0.0','1.1.0','1.2.0','1.3.0','1.4.0']
    tags=[repo+':'+v for v in versions]
    with tempfile.TemporaryDirectory(prefix=project) as folder:
        root=Path(folder);deploy=root/'deploy';deploy.mkdir();(deploy/'.env').write_text('KEEP_SETTING=yes\n')
        (deploy/'compose.yaml').write_text('services:\n  tms:\n    image: '+tags[-1]+'\n')
        agent=Updater(deploy,root/'state',root/'key',project=project,image_repository=repo)
        try:
            identities={}
            for tag,version in zip(tags,versions):
                context=root/version;context.mkdir();(context/'VERSION').write_text(version+'\n')
                (context/'Dockerfile').write_text('FROM tusk-management-system:1.3.1\nCOPY VERSION /app/VERSION\n')
                run(['docker','build','--network','none','-t',tag,str(context)])
                identities[version]=json.loads(run(['docker','image','inspect',tag]))[0]['Id']
            run(['docker','image','tag',tags[0],other])
            run(['docker','create','--name',stopped,'--network','none',tags[2]])
            agent.start_tms()
            jobs={}
            for index,version in enumerate(versions):
                job=agent.root/str(uuid.uuid4());(job/'package').mkdir(parents=True)
                (job/'package/VERSION').write_text(version);(job/'package/tms-image.tar').write_bytes(b'fixture image')
                (job/'data.tar').write_bytes(b'fixture backup');(job/'previous.env').write_text('KEEP=yes\n')
                previous=versions[max(0,index-1)]
                (job/'job.json').write_text(json.dumps(dict(schema=1,project=project,jobId=job.name,phase='succeeded',version=version,previousVersion=previous,newImage=identities[version],oldImage=identities[previous],updatedAt=index)))
                jobs[version]=job
            agent.save(phase='succeeded',version='1.4.0',previousVersion='1.3.0',jobId=jobs['1.4.0'].name,oldImage=identities['1.3.0'],newImage=identities['1.4.0'],cleanupPending=True)
            agent.cleanup_after_success()
            assert agent.state['phase']=='succeeded',agent.status()
            assert not jobs['1.1.0'].exists() and not jobs['1.2.0'].exists()
            assert (jobs['1.4.0']/'data.tar').exists()
            assert jobs['1.3.0'].exists() and not (jobs['1.3.0']/'data.tar').exists()
            old=subprocess.run(['docker','image','inspect',tags[1]],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            assert old.returncode!=0,'Unused old TMS image survived cleanup'
            for tag in [tags[0],tags[2],tags[3],tags[4],other]:run(['docker','image','inspect',tag])
            run(['docker','container','inspect',stopped])
            assert agent.state['cleanup']['warnings']==0,agent.status()
            print('Actual Docker retention: current/previous kept, old backups/image removed, stopped-container and shared service images preserved',flush=True)
        finally:
            assert project.startswith('tms-retention-smoke-')
            run(agent.compose+['down','--volumes','--remove-orphans'])
            subprocess.run(['docker','container','rm',stopped],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)
            for tag in tags+[other]:subprocess.run(['docker','image','rm',tag],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)


if __name__=='__main__':main()
