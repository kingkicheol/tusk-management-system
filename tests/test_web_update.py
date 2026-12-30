import hashlib
import io
import json
import subprocess
import socket
import socketserver
import threading
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app
from update_client import UpdateClient, UpdateClientError
from update_admin import UpdateAdmin
from updater.agent import Updater, handler, publish_web_key
from updater.package import validate_package, PackageError


def tar_bytes(files):
    stream=io.BytesIO()
    with tarfile.open(fileobj=stream,mode='w') as tar:
        for name,body in files.items():
            info=tarfile.TarInfo(name);info.size=len(body);tar.addfile(info,io.BytesIO(body))
    return stream.getvalue()


def package_bytes(version='1.3.0',platform='linux/amd64',extra_tag=False):
    image=tar_bytes({'manifest.json':json.dumps([{'Config':'config.json','RepoTags':['tusk-management-system:'+version]+(['other:latest'] if extra_tag else []),'Layers':[]}]).encode(),
                     'config.json':json.dumps({'os':'linux','architecture':'amd64'}).encode()})
    files={'tms-image.tar':image,'compose.yaml':('services:\n  tms:\n    image: tusk-management-system:'+version+'\n').encode(),
           '.env.example':b'TMS_PORT=8080\n','platform.txt':platform.encode(),'install.sh':b'NEVER_EXECUTE_UPLOADED_SCRIPT',
           'README.md':b'instructions','VERSION':version.encode(),'CHANGELOG.md':('## v'+version+'\nrelease notes').encode()}
    files['SHA256SUMS']=''.join(hashlib.sha256(v).hexdigest()+'  '+k+'\n' for k,v in files.items()).encode()
    return tar_bytes({'tms-deploy/'+k:v for k,v in files.items()})


class UpdatePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def check(self,raw):
        archive=self.root/'bundle.tar';archive.write_bytes(raw)
        return validate_package(archive,self.root/'checked','linux/amd64','1.2.0')

    def test_valid_package_checks_image_platform_and_notes_without_running_scripts(self):
        result=self.check(package_bytes())
        self.assertEqual(result['version'],'1.3.0');self.assertIn('release notes',result['notes'])
        self.assertEqual((self.root/'checked/install.sh').read_bytes(),b'NEVER_EXECUTE_UPLOADED_SCRIPT')

    def test_wrong_platform_old_version_extra_image_and_corruption_are_rejected(self):
        for raw in [package_bytes(platform='linux/arm64'),package_bytes(version='1.2.0'),package_bytes(extra_tag=True),b'bad tar']:
            with self.assertRaises(PackageError):self.check(raw)
            self.assertFalse((self.root/'checked').exists())

    def test_traversal_links_and_duplicate_members_are_rejected(self):
        for link in (False,True):
            stream=io.BytesIO()
            with tarfile.open(fileobj=stream,mode='w') as t:
                info=tarfile.TarInfo('tms-deploy/../../escape')
                if link:info.type=tarfile.SYMTYPE;info.linkname='/etc/passwd'
                t.addfile(info)
            with self.assertRaises(PackageError):self.check(stream.getvalue())
        self.assertFalse((self.root/'escape').exists())

    def test_modified_file_checksum_is_rejected(self):
        with tarfile.open(fileobj=io.BytesIO(package_bytes())) as source:
            files={m.name:source.extractfile(m).read() for m in source}
        files['tms-deploy/install.sh']=b'changed after manifest'
        with self.assertRaisesRegex(PackageError,'체크섬'):self.check(tar_bytes(files))


class UpdateAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.deploy=self.root/'deploy';self.deploy.mkdir();(self.deploy/'.env').write_text('TMS_PORT=9001\nKEEP=yes\n')
        (self.deploy/'compose.yaml').write_text('services:\n  tms:\n    image: ${TMS_IMAGE:-tusk-management-system:1.2.0}\n')
        self.key=self.root/'admin.key';self.key.write_text('test-admin-key-with-at-least-32-characters')
        self.commands=[];self.fail=None
        self.agent=Updater(self.deploy,self.root/'state',self.key,self.run_command)
        job=self.agent.root/'job1';(job/'package').mkdir(parents=True);(job/'package/tms-image.tar').write_bytes(b'fake image')
        self.agent.save(phase='loading',jobId='job1',version='1.3.0',previousVersion='1.2.0',image='tusk-management-system:1.3.0',platform='linux/amd64')
        self.agent.healthy=lambda version:version!='broken'

    def run_command(self,args,**kwargs):
        self.commands.append((args,kwargs.get('stdin') is not None))
        if self.fail and self.fail(args):raise subprocess.CalledProcessError(1,args)
        out=b''
        if args[-4:]==['ps','-a','-q','tms']:out=b'a'*64
        elif args[:2]==['docker','inspect']:
            out=json.dumps([dict(Id='a'*64,Image='sha256:old',Config={'Labels':{'com.docker.compose.project':'tusk-management-system','com.docker.compose.service':'tms'}},Mounts=[dict(Destination='/app/instance',Type='volume',Name='tusk-management-system_tms-data')],State={'Running':True,'Health':{'Status':'healthy'}})]).encode()
        elif args[:3]==['docker','image','inspect']:out=json.dumps([dict(Id='sha256:new',Os='linux',Architecture='amd64')]).encode()
        elif args[:2]==['docker','exec']:out=b'1.2.0'
        if kwargs.get('stdout') is not subprocess.PIPE:
            kwargs['stdout'].write(b'backup data');out=None
        return SimpleNamespace(stdout=out)

    @unittest.skipUnless(hasattr(__import__('os'), 'chown'), 'POSIX ownership required')
    def test_internal_web_key_is_restricted_and_not_in_state(self):
        directory=self.root/'runtime';directory.mkdir()
        with patch('updater.agent.os.chown') as ownership:
            publish_web_key(self.key,directory)
        ownership.assert_called_once_with(directory/'web.key.tmp',0,10001)
        self.assertEqual((directory/'web.key').read_text(),self.key.read_text())
        self.assertEqual((directory/'web.key').stat().st_mode & 0o777,0o440)
        self.assertFalse((directory/'web.key.tmp').exists())
        self.assertNotIn(self.key.read_text(),self.agent.state_file.read_text())

    def test_success_preserves_configuration_and_only_recreates_tms(self):
        with patch.object(self.agent,'cleanup_after_success') as cleanup:
            self.agent.perform()
        cleanup.assert_called_once()
        self.assertEqual(self.agent.status()['phase'],'succeeded')
        env=(self.deploy/'.env').read_text();self.assertIn('TMS_PORT=9001',env);self.assertIn('KEEP=yes',env);self.assertIn('TMS_IMAGE=tusk-management-system:1.3.0',env)
        commands=[a for a,_ in self.commands]
        self.assertTrue(any(a[-8:]==['up','-d','--no-build','--pull','never','--no-deps','--force-recreate','tms'] for a in commands))
        self.assertFalse(any('down' in a or 'install.sh' in ' '.join(a) for a in commands))
        self.assertTrue((self.agent.root/'job1/data.tar').exists())
        self.assertNotIn('test-admin-key',json.dumps(self.agent.status()))

    def test_failed_health_restores_data_before_starting_previous_immutable_image(self):
        self.agent.healthy=lambda version:version=='1.2.0'
        self.agent.perform()
        self.assertEqual(self.agent.status()['phase'],'rolled_back')
        self.assertIn('TMS_IMAGE=sha256:old',(self.deploy/'.env').read_text())
        restore=[a for a,stdin in self.commands if stdin]
        self.assertEqual(len(restore),1);self.assertIn('tusk-management-system_tms-data:/data',restore[0])
        self.assertIn('sha256:old',restore[0])

    def test_preflight_failure_never_stops_running_tms(self):
        self.fail=lambda a:a[:3]==['docker','image','load']
        with patch.object(self.agent,'cleanup_after_success') as cleanup:
            self.agent.perform()
        cleanup.assert_not_called();self.assertEqual(self.agent.status()['phase'],'failed')
        self.assertFalse(any('stop' in a for a,_ in self.commands))

    def test_backup_failure_restarts_old_without_restoring_incomplete_backup(self):
        self.fail=lambda a:any('tarfile.open(fileobj=sys.stdout' in x for x in a)
        self.agent.perform();self.assertEqual(self.agent.status()['phase'],'rolled_back')
        self.assertFalse(any(stdin for _,stdin in self.commands))

    def test_restart_during_switch_uses_saved_backup_and_invalid_keys_fail(self):
        self.assertTrue(self.agent.authorized(self.key.read_text()))
        self.assertFalse(self.agent.authorized('bad'));self.assertFalse(self.agent.authorized('é'*32))
        job=self.agent.root/'job1';(job/'previous.env').write_text('KEEP=yes\n');(job/'data.tar').write_bytes(b'backup')
        self.agent.save(phase='checking',stopped=True,restoreData=True,oldImage='sha256:old',volume='tusk-management-system_tms-data')
        self.agent.recover();self.assertEqual(self.agent.status()['phase'],'rolled_back')

    def test_unrecoverable_health_is_explicit_and_keeps_backup(self):
        self.agent.healthy=lambda version:False
        self.agent.perform();self.assertEqual(self.agent.status()['phase'],'recovery_failed')
        self.assertTrue((self.agent.root/'job1/data.tar').exists())


class UpdateProxyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        env=patch.dict('os.environ',{'TMS_UPDATE_ADMIN_USERNAME':'admin','TMS_UPDATE_ADMIN_PASSWORD':'test-password'})
        env.start();self.addCleanup(env.stop)
        self.app=create_app(self.temp.name);self.client=self.app.test_client()

    def login(self):
        response=self.client.post('/api/update/auth',json={'username':'admin','password':'test-password'})
        self.assertEqual(response.status_code,200)
        return {'X-TMS-Update-CSRF':response.json['csrfToken']}

    def test_session_and_origin_required_before_upload_and_no_secret_returned(self):
        with patch.object(UpdateClient,'call',return_value={'phase':'ready','jobId':'J1'}) as call, patch.object(UpdateAdmin,'internal_key',return_value='internal-secret'):
            self.assertEqual(self.client.post('/api/update/upload',data=b'x',content_type='application/octet-stream').status_code,401)
            self.assertEqual(self.client.post('/api/update/upload',data=b'x',content_type='application/octet-stream',headers={'X-TMS-Update-Key':'old-key'}).status_code,401)
            headers=self.login()
            self.assertEqual(self.client.post('/api/update/apply',json={'jobId':'J1'},headers={**headers,'Origin':'https://other.example'}).status_code,403)
            self.assertEqual(call.call_count,0)
            reply=self.client.post('/api/update/upload',data=b'fake tar',content_type='application/octet-stream',headers=headers)
            self.assertEqual(reply.status_code,200);self.assertEqual(call.call_count,2)
            self.assertEqual(call.call_args.kwargs['key'],'internal-secret')
            self.assertNotIn('internal-secret',reply.get_data(as_text=True));self.assertEqual(reply.headers['Cache-Control'],'no-store')
            second=self.app.test_client()
            self.assertEqual(second.post('/api/update/apply',json={'jobId':'J1'},headers=headers).status_code,401)

    def test_maintenance_blocks_commands_but_keeps_update_status_readable(self):
        with patch.object(UpdateClient,'status',return_value={'available':True,'phase':'switching'}):
            self.assertEqual(self.client.post('/api/settings',json={'host':'example'}).status_code,423)
            self.assertEqual(self.client.post('/api/tasks',json={}).json['submitted'],False)
            self.assertEqual(self.client.get('/api/update/status').status_code,200)
            self.assertEqual(self.client.get('/api/update/auth').status_code,200)
        self.assertIn('version',self.client.get('/api/version').json)

    def test_tar_upload_has_its_own_large_limit(self):
        headers=self.login()
        with patch.object(UpdateClient,'call',return_value={'phase':'ready'}), patch.object(UpdateAdmin,'internal_key',return_value='internal-secret'):
            result=self.client.post('/api/update/upload',data=b'x'*(21*1024*1024),content_type='application/octet-stream',headers=headers)
            self.assertEqual(result.status_code,200)

    def test_missing_agent_does_not_break_normal_local_settings(self):
        with patch.object(UpdateClient,'call',side_effect=UpdateClientError('not installed')):
            self.assertFalse(self.client.get('/api/update/status').json['available'])
            self.assertEqual(self.client.post('/api/settings',json={'host':''}).status_code,200)


@unittest.skipUnless(hasattr(socket,'AF_UNIX') and hasattr(socketserver,'UnixStreamServer'),'Linux Unix socket required')
class UnixUpdateIntegrationTests(unittest.TestCase):
    def test_stream_upload_key_rejection_and_apply_use_real_unix_http_without_docker(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);deploy=root/'deploy';deploy.mkdir();(deploy/'.env').write_text('TMS_PORT=8080\n')
            key=root/'key';key.write_text('test-admin-key-with-at-least-32-characters')
            agent=Updater(deploy,root/'state',key)
            agent.current=lambda:('1.2.0','linux/amd64',{})
            completed=threading.Event()
            def perform():agent.save(phase='succeeded');completed.set()
            agent.perform=perform
            class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):daemon_threads=True
            path=str(root/'control.sock')
            with Server(path,handler(agent)) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    with patch.dict('os.environ',{'TMS_UPDATER_SOCKET':path}):
                        client=UpdateClient()
                        self.assertEqual(client.call('/status')['phase'],'idle')
                        with self.assertRaises(UpdateClientError) as rejected:client.call('/authorize',key='wrong')
                        self.assertEqual(rejected.exception.status,403)
                        raw=package_bytes();packet=client.call('/upload',stream=io.BytesIO(raw),length=len(raw),key=key.read_text())
                        self.assertEqual(packet['phase'],'ready')
                        client.call('/apply',payload={'jobId':packet['jobId']},key=key.read_text())
                        self.assertTrue(completed.wait(2));self.assertEqual(client.call('/status')['phase'],'succeeded')
                        self.assertNotIn(key.read_text(),agent.state_file.read_text())
                        with patch.dict('os.environ',{'TMS_UPDATE_ADMIN_USERNAME':'admin','TMS_UPDATE_ADMIN_PASSWORD':'admin-password','TMS_UPDATER_KEY_FILE':str(key)}):
                            web=create_app(root/'web-data').test_client()
                            login=web.post('/api/update/auth',json={'username':'admin','password':'admin-password'})
                            self.assertEqual(login.status_code,200)
                            headers={'X-TMS-Update-CSRF':login.json['csrfToken']}
                            reply=web.post('/api/update/upload',data=raw,content_type='application/octet-stream',headers=headers)
                            self.assertEqual(reply.status_code,200,reply.json)
                            self.assertNotIn(key.read_text(),reply.get_data(as_text=True))
                            completed.clear()
                            self.assertEqual(web.post('/api/update/apply',json={'jobId':reply.json['jobId']},headers=headers).status_code,200)
                            self.assertTrue(completed.wait(2))

                finally:server.shutdown();thread.join()
