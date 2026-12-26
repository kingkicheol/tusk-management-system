import io
import json
import tempfile
import unittest
from unittest.mock import patch

from app import create_app


class StockModifyTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.client=create_app(self.directory.name).test_client()
        self.client.post('/api/settings',json={'host':'127.0.0.1'})
        self.modified=[]
        self.reject=False
        self.fail=False
        outer=self
        class Opener:
            def open(self,req,timeout):
                if req.full_url.endswith('/storage/modify'):
                    outer.modified.append(json.loads(req.data))
                    if outer.fail:raise TimeoutError('test timeout')
                    result={'code':400,'msg':'AREA NOT SUPPORTED'} if outer.reject else {'code':200,'msg':'success'}
                else:
                    result={'code':200,'data':{'mapDataList':[{'dataCode':'500403','dataType':40,'storageList':[{'name':'a1'}]}], 'mapAreaList':[{'areaName':'area_a','isDoor':False},{'areaName':'door','isDoor':True}]}}
                return io.BytesIO(json.dumps(result).encode())
        self.patcher=patch('urllib.request.build_opener',return_value=Opener())
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop();self.directory.cleanup()

    def send(self,**values):
        return self.client.post('/api/storage/modify',json={'sample':False,'mapName':'M','name':'a1','kind':'workbench','action':'in'}|values)

    def test_workbench_in_out_send_storage_names(self):
        self.assertEqual(self.send().status_code,200)
        self.assertEqual(self.send(action='out').status_code,200)
        self.assertEqual(self.modified,[[{'name':'a1','carrierId':'1'}],[{'name':'a1','carrierId':None}]])

    def test_area_passes_name_once_without_expanding_workbenches(self):
        self.assertEqual(self.send(name='area_a',kind='area').status_code,200)
        self.assertEqual(self.modified,[[{'name':'area_a','carrierId':'1'}]])
        self.assertEqual(self.send(name='area_a',kind='area',action='out').status_code,200)
        self.assertEqual(self.modified[-1],[{'name':'area_a','carrierId':None}])

    def test_invalid_requests_never_modify_upstream(self):
        for values in [{'sample':True},{'name':'500403'},{'name':'door','kind':'area'},{'name':'area_a','kind':'workbench'},{'action':'invalid'},{'kind':'invalid'}]:
            self.assertEqual(self.send(**values).status_code,400)
        self.assertEqual(self.modified,[])
        response=self.client.post('/api/storage/modify',json={},headers={'Origin':'https://other.example'})
        self.assertEqual(response.status_code,403)

    def test_area_rejection_has_no_fallback_or_retry(self):
        self.reject=True
        response=self.send(name='area_a',kind='area')
        self.assertEqual(response.status_code,400)
        self.assertIn('거부',response.json['error'])
        self.assertEqual(len(self.modified),1)

    def test_timeout_reports_uncertainty_without_retry(self):
        self.fail=True
        response=self.send()
        self.assertEqual(response.status_code,502)
        self.assertIn('자동 재전송하지 않았습니다',response.json['error'])
        self.assertEqual(len(self.modified),1)
