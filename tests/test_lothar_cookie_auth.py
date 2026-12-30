import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app import create_app


class CookieAuthTests(unittest.TestCase):
    def test_cookie_only_login_verified_forwarded_expired_and_never_persisted(self):
        observed = []
        state = {'valid': True}
        storage = dict(id=201, name='a1', tkMapId=5, lockStatus='unlock')
        task = dict(taskId='T1', status='COMPLETED', agvExc='R1', oriText='a1', destText='b1', endTime=1000)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, result, login=False):
                raw = json.dumps(result).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                if login:
                    self.send_header('Set-Cookie', 'tusk.session.id=memory-session-secret; Path=/; HttpOnly; SameSite=Lax')
                    self.send_header('Set-Cookie', 'password=DO_NOT_KEEP; Path=/')
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                cookie = self.headers.get('Cookie', '')
                observed.append((self.path, cookie))
                if self.path == '/prod-api/login':
                    assert body == {'username': 'operator', 'password': 'not-persisted-password'}
                    self.respond({'code': 200, 'msg': 'success'}, login=True)
                elif self.path == '/rpc/task/info':
                    self.respond({'code': 200, 'data': [task]})
                elif self.path == '/rpc/map/info':
                    self.respond({'code':200, 'data':{'id':5,'mapDataList':[{'dataType':40,'dataCode':'500403','storageList':[{'name':'a1'}]},{'dataType':40,'dataCode':'500404','storageList':[{'name':'a2'}]}],'mapAreaList':[{'areaName':'A','allPoints':['a1']},{'areaName':'B','allPoints':['a2']}]}})
                elif self.path == '/rpc/storage/info':
                    self.respond({'code':200,'data':[{'name':'a1','carrierId':'BOX','lockStatus':storage['lockStatus']},{'name':'a2','carrierId':None,'lockStatus':'unlock'}]})
                elif self.path == '/prod-api/huskar/createHuskarTask':
                    assert body['taskMode']=='CLEAR' and body['taskType']=='SEND_TASK'
                    assert body['taskName']=='CLEAR-1' and json.loads(body['targets'])==['A','B']
                    self.respond({'code':200} if 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                elif self.path == '/prod-api/tkmap/mapStorage/data':
                    self.respond({'content':[storage]} if 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                elif self.path == '/prod-api/tkmap/mapStorage/status':
                    assert body == {'ids':[201], 'lockStatus':'lock'}
                    if 'tusk.session.id=memory-session-secret' in cookie:
                        storage['lockStatus'] = 'lock'
                        self.respond({'code':200})
                    else:
                        self.respond({'code':401})
                elif self.path == '/prod-api/task/taskLothar/data':
                    self.respond({'content': [task | {'additionalFlag':'["C"]'}]} if 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                elif self.path == '/prod-api/task/taskLothar/getTaskDetail':
                    self.respond({'code':200,'data':[{'taskId':'T1','taskDetailId':'D1','destText':'b1','actionList':['drop'],'status':'CREATED'}]} if 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                elif self.path == '/prod-api/task/taskLothar/modifyDetail':
                    assert body == {'taskId':'T1','taskDetailId':'D1','destText':'b2'}
                    self.respond({'code':200} if 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                else:
                    self.respond({'code': 404})

            def do_GET(self):
                cookie = self.headers.get('Cookie', '')
                observed.append((self.path, cookie))
                if self.path == '/prod-api/getInfo':
                    self.respond({'code':200,'user':{'username':'operator'}} if state['valid'] and 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                elif self.path == '/rpc/task/config':
                    self.respond({'code':200,'data':[{'name':'DEF'}]})
                elif self.path == '/prod-api/huskar/lego/data':
                    self.respond([{'name':'DEF'}] if 'tusk.session.id=memory-session-secret' in cookie else {'code':401})
                elif self.path == '/prod-api/logout':
                    self.respond({'code':200})
                else:
                    self.respond({'code':404})
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory, patch('app.API_PORT', server.server_port), patch.dict('os.environ', {'LOTHAR_WEB_PORT':str(server.server_port), 'LOTHAR_API_TOKEN':''}):
                app = create_app(directory)
                client = app.test_client()
                client.post('/api/settings', json={'host':'127.0.0.1'})
                login = client.post('/api/lothar-auth/login', json={'username':'operator','password':'not-persisted-password'})
                self.assertEqual(login.status_code, 200, login.json)
                self.assertTrue(login.json['loggedIn'])
                self.assertEqual(login.json['source'], 'session')
                self.assertIsNone(login.headers.get('Set-Cookie'), 'Lothar cookies must never be sent to the TMS browser')
                self.assertNotIn('memory-session-secret', login.get_data(as_text=True))
                self.assertTrue(client.get('/api/lothar-auth').json['loggedIn'])
                locked = client.post('/api/storage/lock', json={'sample':False,'mapName':'M','name':'a1','kind':'workbench','action':'lock'})
                self.assertEqual(locked.status_code, 200, locked.json)
                self.assertTrue(locked.json['changed'])
                self.assertTrue(any(p == '/prod-api/tkmap/mapStorage/status' and 'memory-session-secret' in c for p,c in observed))
                packet = client.get('/api/task-list').json
                self.assertEqual(packet['tasks'][0]['indicator'], 'red')
                self.assertEqual(packet['warning'], '')
                self.assertTrue(any(p == '/prod-api/task/taskLothar/data' and 'memory-session-secret' in c for p,c in observed))
                task['status'] = 'EXECUTING'
                editor = client.get('/api/task-edit?taskId=T1')
                self.assertEqual(editor.status_code, 200, editor.json)
                self.assertEqual(editor.headers['Cache-Control'], 'no-store')
                edited = client.post('/api/task-edit', json={'sample':False,'taskId':'T1','requestId':'EDIT-1','revision':editor.json['revision'],'kind':'target','taskDetailId':'D1','destText':'b2'})
                self.assertEqual(edited.status_code, 200, edited.json)
                self.assertTrue(any(p == '/prod-api/task/taskLothar/modifyDetail' and 'memory-session-secret' in c for p,c in observed))
                task['status'] = 'COMPLETED'
                storage['lockStatus']='unlock'
                clear=client.post('/api/tasks',json={'sample':False,'mapName':'M','pick':'A','drop':'B','taskId':'CLEAR-1','configId':'DEF','mode':'clear'})
                self.assertEqual(clear.status_code,200,clear.json)
                self.assertTrue(clear.json['warehouseRequest'])
                self.assertTrue(any(p=='/prod-api/huskar/createHuskarTask' and 'memory-session-secret' in c for p,c in observed))
                self.assertFalse(any('DO_NOT_KEEP' in c or 'password=' in c for _,c in observed))
                self.assertFalse(client.post('/api/lothar-auth/logout', json={}).json['loggedIn'])
                self.assertTrue(any(p == '/prod-api/logout' and 'memory-session-secret' in c for p,c in observed))
                self.assertTrue(client.post('/api/lothar-auth/login', json={'username':'operator','password':'not-persisted-password'}).json['loggedIn'])
                self.assertFalse(create_app(directory).test_client().get('/api/lothar-auth').json['loggedIn'], 'Restart must discard cookies')
                state['valid'] = False
                status = client.get('/api/lothar-auth').json
                self.assertFalse(status['loggedIn'])
                self.assertTrue(status['expired'])
                for path in Path(directory).rglob('*'):
                    if path.is_file():
                        raw = path.read_bytes()
                        self.assertNotIn(b'not-persisted-password', raw)
                        self.assertNotIn(b'memory-session-secret', raw)
        finally:
            server.shutdown()
            server.server_close()
