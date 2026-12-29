import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from updater.agent import Updater


def image(number):
    return 'sha256:'+format(number,'064x')


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.deploy=self.root/'deploy';self.deploy.mkdir()
        self.agent=Updater(self.deploy,self.root/'state',self.root/'key',self.runner)
        self.current_image,self.previous_image=image(4),image(3)
        self.agent.current=lambda:('1.4.0','linux/amd64',{'Image':self.current_image,'State':{'Running':True}})
        self.old=self.job('1.1.0','1.0.0',1,0)
        self.older=self.job('1.2.0','1.1.0',2,1)
        self.previous=self.job('1.3.0','1.2.0',3,2)
        self.current=self.job('1.4.0','1.3.0',4,3)
        self.agent.save(phase='succeeded',jobId=self.current.name,version='1.4.0',previousVersion='1.3.0',oldImage=self.previous_image,newImage=self.current_image,cleanupPending=True)
        self.refs={image(n):['tusk-management-system:1.'+str(n)+'.0'] for n in (1,2,3,4)}
        self.used={};self.removed=[];self.fail_inventory=False;self.fail_removal=False

    def job(self,version,previous,new,old,legacy=False):
        job=self.agent.root/str(uuid.uuid4());(job/'package').mkdir(parents=True)
        (job/'package/VERSION').write_text(version)
        (job/'package/tms-image.tar').write_bytes(b'image')
        (job/'data.tar').write_bytes(b'data')
        (job/'previous.env').write_text('private')
        if not legacy:
            (job/'job.json').write_text(json.dumps(dict(schema=1,project=self.agent.project,jobId=job.name,phase='succeeded',version=version,previousVersion=previous,newImage=image(new),oldImage=image(old),updatedAt=float(new))))
        return job

    def runner(self,*args,**kwargs):
        raise AssertionError('Use run mock')

    def docker_run(self,args,**kwargs):
        if args[:3]==['docker','container','ls']:
            if self.fail_inventory:raise RuntimeError('inventory failure')
            return '\n'.join(self.used)
        if args[:3]==['docker','container','inspect']:
            return json.dumps([{'Image':self.used[c]} for c in args[3:]])
        if args[:3]==['docker','image','ls']:
            return '\n'.join(json.dumps(dict(ID=ident,Repository='tusk-management-system',Tag=tag.split(':')[-1])) for ident,tags in self.refs.items() for tag in tags if tag.startswith('tusk-management-system:'))
        if args[:3]==['docker','image','inspect']:
            return json.dumps([{'Id':args[3],'RepoTags':self.refs.get(args[3],[])}])
        if args[:3]==['docker','image','rm']:
            self.assertEqual(args[3],'--no-prune');self.assertNotIn('--force',args)
            if self.fail_removal:raise RuntimeError('in use now')
            self.removed.append(args[-1]);return ''
        raise AssertionError(args)

    def cleanup(self):
        with patch.object(self.agent,'run',side_effect=self.docker_run):self.agent.cleanup_after_success()

    def test_keeps_current_and_previous_packages_and_only_previous_rollback_backup(self):
        self.cleanup()
        self.assertFalse(self.old.exists());self.assertFalse(self.older.exists())
        self.assertTrue((self.current/'data.tar').exists())
        self.assertTrue((self.current/'previous.env').exists())
        self.assertTrue((self.previous/'package/tms-image.tar').exists())
        self.assertFalse((self.previous/'data.tar').exists());self.assertFalse((self.previous/'previous.env').exists())
        self.assertEqual(set(self.removed),{image(0),image(1),image(2)})
        self.assertEqual(self.agent.state['phase'],'succeeded')
        self.assertFalse(self.agent.state['cleanupPending'])

    def test_protects_stopped_containers_shared_repository_and_current_versions(self):
        self.used={'a'*64:image(1)}
        self.refs[image(2)].append('another-service:stable')
        self.refs[image(0)]=['another-service:latest']
        self.cleanup()
        self.assertEqual(self.removed,[])

    def test_failed_container_inventory_means_no_image_deletions_and_no_rollback(self):
        self.fail_inventory=True;self.cleanup()
        self.assertEqual(self.removed,[]);self.assertEqual(self.agent.state['phase'],'succeeded')
        self.assertGreater(self.agent.state['cleanup']['warnings'],0)

    def test_failed_cleanup_does_not_change_update_success_or_rollback_data(self):
        self.fail_removal=True;self.cleanup()
        self.assertEqual(self.agent.state['phase'],'succeeded')
        self.assertTrue((self.current/'data.tar').exists())
        self.assertGreater(self.agent.state['cleanup']['warnings'],0)

    def test_legacy_jobs_recognized_unknown_folders_and_other_projects_untouched(self):
        legacy=self.job('1.0.0','0.9.0',8,7,legacy=True)
        unrelated=self.agent.root/'not-a-job';unrelated.mkdir();(unrelated/'note').write_text('keep')
        foreign=self.job('1.0.0','0.9.0',9,8)
        record=json.loads((foreign/'job.json').read_text());record['project']='another-service';(foreign/'job.json').write_text(json.dumps(record))
        self.cleanup()
        self.assertFalse(legacy.exists());self.assertTrue((unrelated/'note').exists());self.assertTrue(foreign.exists())

    def test_cleanup_resumes_after_service_restart(self):
        self.agent.save(cleanupPending=True)
        restored=Updater(self.deploy,self.agent.root,self.root/'key')
        self.assertTrue(restored.cleaning)
        with patch.object(restored,'cleanup_after_success') as cleanup:restored.recover()
        cleanup.assert_called_once()

    def test_no_cleanup_on_failed_or_rolled_back_updates(self):
        for phase in ('failed','rolled_back','recovery_failed'):
            self.agent.state['phase']=phase
            with patch.object(self.agent,'run',side_effect=AssertionError('must not run Docker')):
                self.agent.cleanup(dict(jobsRemoved=0,backupsRemoved=0,imagesRemoved=0,warnings=0))
            self.assertTrue(self.old.exists())

    def test_version_mismatch_skips_all_deletion(self):
        self.agent.current=lambda:('2.0.0','linux/amd64',{'Image':image(99),'State':{'Running':True}})
        self.cleanup();self.assertTrue(self.old.exists());self.assertEqual(self.removed,[])

    def test_symlink_job_does_not_escape_root(self):
        outside=self.root/'outside';outside.mkdir();(outside/'keep').write_text('keep')
        link=self.agent.root/str(uuid.uuid4())
        try:link.symlink_to(outside,target_is_directory=True)
        except OSError:self.skipTest('symlink privilege unavailable')
        self.cleanup();self.assertTrue((outside/'keep').exists());self.assertTrue(link.is_symlink())
