import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image
from app import create_app


DELIVERY_STATES = [{"name":"a1","carrierId":"BOX","lockStatus":"unlock"}, {"name":"a2","carrierId":None,"lockStatus":"unlock"}]


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(self.temp.name)
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def test_settings_persist_and_reject_bad_values(self):
        self.assertEqual(self.client.post('/api/settings', json={'host':'http://bad:77'}).status_code,400)
        self.assertEqual(self.client.post('/api/settings', json={'resolution':0}).status_code,400)
        self.assertEqual(self.client.post('/api/settings', json={'originX':'NaN'}).status_code,400)
        fixed=self.client.post('/api/settings', json={'port':65536,'scheme':'https'})
        self.assertEqual(fixed.json['port'],7777)
        self.assertEqual(fixed.json['scheme'],'http')
        self.assertEqual(self.client.post('/api/settings', json={'host':'192.168.1.5','originX':-15}).status_code,200)
        other=create_app(self.temp.name).test_client()
        self.assertEqual(other.get('/api/settings').json['originX'],-15)

    def test_background_conversion_and_preservation(self):
        image=io.BytesIO()
        Image.new('L',(20,30),255).save(image,format='PPM')
        image.seek(0)
        res=self.client.post('/api/background',data={'file':(image,'map.pgm')})
        self.assertEqual(res.status_code,200)
        result=self.client.get('/api/background')
        self.assertEqual(result.mimetype,'image/png')
        self.assertEqual(Image.open(io.BytesIO(result.data)).size,(20,30))
        original=result.data
        result.close()
        bad=self.client.post('/api/background',data={'file':(io.BytesIO(b'not image'),'bad.png')})
        self.assertEqual(bad.status_code,400)
        with self.client.get('/api/background') as again:
            self.assertEqual(again.data,original)
        self.assertTrue(self.client.get('/api/settings').json['hasBackground'])
        self.client.delete('/api/background')
        self.assertEqual(self.client.get('/api/background').status_code,404)

    def test_empty_connection_and_demo(self):
        self.assertEqual(self.client.get('/api/maps').status_code,400)
        self.assertEqual(self.client.get('/').status_code,200)
        demo=self.client.get('/api/demo').json
        ids={p['dataCode'] for p in demo['mapDataList']}
        self.assertTrue(all(e['nodeStart'] in ids and e['nodeEnd'] in ids for e in demo['mapLineList']))

    def test_real_http_contract(self):
        received=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                received.append((self.command,self.path,None))
                self.reply([{'name':'DEF'}] if self.path=='/rpc/task/config' else ['작업장 A'])
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append((self.command,self.path,body))
                if self.path=='/rpc/storage/info':
                    self.reply(DELIVERY_STATES)
                    return
                self.reply(None if self.path=='/rpc/task/create' else {'mapDataList':[{'dataCode':'500403','x':3,'y':4,'dataType':40,'storageList':[{'name':'a1'}]},{'dataCode':'500405','x':4,'y':5,'dataType':40,'storageList':[{'name':'a2'}]}], 'mapLineList':[]})
            def reply(self,data):
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'code':200,'data':data}).encode())
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        port_patch=patch('app.API_PORT',server.server_port)
        port_patch.start()
        try:
            self.client.post('/api/settings',json={'host':'127.0.0.1','port':server.server_port})
            self.assertEqual(self.client.get('/api/maps').json,['작업장 A'])
            result=self.client.get('/api/map',query_string={'name':'작업장 A'})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json['mapDataList'][0]['dataCode'],'500403')
            self.assertEqual(received,[('GET','/rpc/map/name',None),('POST','/rpc/map/info',{'mapName':'작업장 A'})])
            self.assertEqual(self.client.get('/api/task-configs').json,[{'name':'DEF'}])
            payload={'sample':False,'mapName':'작업장 A','pick':'a1','drop':'a2','configId':'DEF','mode':'single','taskId':'TEST-001'}
            created=self.client.post('/api/tasks',json=payload)
            self.assertEqual(created.status_code,200,created.json)
            self.assertEqual(received[-1],('POST','/rpc/task/create',{'taskId':'TEST-001','targets':['a1','a2'],'configId':'DEF'}))
            calls=len(received)
            self.assertEqual(self.client.post('/api/tasks',json=payload).json,created.json)
            self.assertEqual(len(received),calls,'Duplicate task must not reach upstream')
            self.assertEqual(self.client.post('/api/tasks',json=payload|{'drop':'A3'}).status_code,409)
            self.assertEqual(self.client.post('/api/tasks',json=payload|{'taskId':'TEST-002','drop':'MISSING'}).status_code,400)
            self.assertEqual(self.client.post('/api/tasks',json=payload|{'taskId':'TEST-003','configId':'MISSING'}).status_code,400)
            before=len([x for x in received if x[1]=='/rpc/task/create'])
            numeric=self.client.post('/api/tasks',json=payload|{'taskId':'TEST-ID-REJECT','pick':'500403','drop':'500405'})
            self.assertEqual(numeric.status_code,400)
            self.assertEqual(len([x for x in received if x[1]=='/rpc/task/create']),before)
        finally:
            port_patch.stop()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_task_validation_and_origin(self):
        payload={'sample':False,'mapName':'작업장 A','pick':'a1','drop':'a1','configId':'DEF','mode':'single','taskId':'TEST-001'}
        self.assertEqual(self.client.post('/api/tasks',json=payload).status_code,400)
        self.assertEqual(self.client.post('/api/tasks',json=payload|{'sample':True}).status_code,400)
        self.assertEqual(self.client.post('/api/tasks',json=payload|{'mode':'loop'}).status_code,400)
        self.assertEqual(self.client.post('/api/tasks',json=payload,headers={'Origin':'https://other.example'}).status_code,403)

    def test_area_target_combinations(self):
        calls=[]
        self.client.post('/api/settings',json={'host':'127.0.0.1'})
        class Opener:
            def open(self,req,timeout):
                if req.full_url.endswith('/task/create'):
                    calls.append(json.loads(req.data))
                    value=None
                elif req.full_url.endswith('/storage/info'):
                    value=DELIVERY_STATES
                elif req.full_url.endswith('/task/config'):
                    value=[{'name':'DEF'}]
                else:
                    value={'mapDataList':[{'dataCode':'500403','dataType':40,'storageList':[{'name':'a1'}]},{'dataCode':'500405','dataType':40,'storageList':[{'name':'a2'}]}], 'mapAreaList':[{'areaName':'area_a','allPoints':['a1','a2']},{'areaName':'area_b','allPoints':['a2']},{'areaName':'door','isDoor':True}]}
                return io.BytesIO(json.dumps({'code':200,'data':value}).encode())
        base={'sample':False,'mapName':'M','configId':'DEF','mode':'single'}
        with patch('urllib.request.build_opener',return_value=Opener()):
            for i,(pick,drop) in enumerate([('a1','a2'),('a1','area_a'),('area_a','area_b')]):
                response=self.client.post('/api/tasks',json=base|{'pick':pick,'drop':drop,'taskId':f'ALLOW-{i}'})
                self.assertEqual(response.status_code,200,response.json)
                self.assertEqual(calls[-1]['targets'],[pick,drop])
            before=len(calls)
            for i,(pick,drop) in enumerate([('area_a','a1'),('area_b','a2'),('a1','door'),('area_a','area_a'),('area_a','MISSING')]):
                response=self.client.post('/api/tasks',json=base|{'pick':pick,'drop':drop,'taskId':f'DENY-{i}'})
                self.assertEqual(response.status_code,400,response.json)
            self.assertEqual(len(calls),before,'Forbidden routes must never reach task/create')

    def test_uncertain_task_is_never_automatically_retried(self):
        from unittest.mock import patch
        from urllib.error import URLError
        payload={'sample':False,'mapName':'M','pick':'a1','drop':'a2','configId':'DEF','mode':'single','taskId':'TIMEOUT-001'}
        self.client.post('/api/settings',json={'host':'127.0.0.1'})
        calls=[]
        class Opener:
            def open(self,req,timeout):
                calls.append(req.full_url)
                if req.full_url.endswith('/task/create'):
                    raise URLError('test timeout')
                value=DELIVERY_STATES if req.full_url.endswith('/storage/info') else [{'name':'DEF'}] if req.full_url.endswith('/task/config') else {'mapDataList':[{'dataCode':'500403','dataType':40,'storageList':[{'name':'a1'}]},{'dataCode':'500405','dataType':40,'storageList':[{'name':'a2'}]}]}
                return io.BytesIO(json.dumps({'code':200,'data':value}).encode())
        with patch('urllib.request.build_opener',return_value=Opener()):
            first=self.client.post('/api/tasks',json=payload)
            self.assertEqual(first.status_code,502)
            self.assertEqual(first.json['taskId'],'TIMEOUT-001')
            second=self.client.post('/api/tasks',json=payload)
            self.assertEqual(second.status_code,409)
        self.assertEqual(len([x for x in calls if x.endswith('/task/create')]),1)

    def test_explicit_rejection_is_not_reported_as_unknown(self):
        from unittest.mock import patch
        payload={'sample':False,'mapName':'M','pick':'a1','drop':'a2','configId':'DEF','mode':'single','taskId':'REJECT-001'}
        self.client.post('/api/settings',json={'host':'127.0.0.1'})
        class Opener:
            def open(self,req,timeout):
                if req.full_url.endswith('/task/create'):
                    return io.BytesIO(json.dumps({'code':400,'msg':'STORAGE/AREA [a1] NOT EXIST'}).encode())
                value=DELIVERY_STATES if req.full_url.endswith('/storage/info') else [{'name':'DEF'}] if req.full_url.endswith('/task/config') else {'mapDataList':[{'dataCode':'500403','dataType':40,'storageList':[{'name':'a1'}]},{'dataCode':'500405','dataType':40,'storageList':[{'name':'a2'}]}]}
                return io.BytesIO(json.dumps({'code':200,'data':value}).encode())
        with patch('urllib.request.build_opener',return_value=Opener()):
            response=self.client.post('/api/tasks',json=payload)
        self.assertEqual(response.status_code,400)
        self.assertIn('거부',response.json['error'])
        self.assertNotIn('결과를 확인하지 못',response.json['error'])


if __name__ == '__main__':
    unittest.main()
