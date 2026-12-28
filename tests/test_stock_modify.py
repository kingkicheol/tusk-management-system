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
        self.reject_names=set()
        self.fail_names=set()
        self.area_members='["a1","a2","a1"]'
        outer=self
        class Opener:
            def open(self,req,timeout):
                if req.full_url.endswith('/storage/modify'):
                    outer.modified.append(json.loads(req.data))
                    target=json.loads(req.data)[0]['name']
                    if outer.fail or target in outer.fail_names:raise TimeoutError('test timeout')
                    result={'code':400,'msg':'AREA NOT SUPPORTED'} if outer.reject or target in outer.reject_names else {'code':200,'msg':'success'}
                elif req.full_url.endswith('/storage/info'):
                    result={'code':200,'data':[{'name':'a2'},{'name':'a2'},{'name':'not_on_this_map'}]}
                else:
                    result={'code':200,'data':{'mapDataList':[{'dataCode':'500403','dataType':40,'storageList':[{'name':'a1'}]},{'dataCode':'500405','dataType':40,'storageList':[{'name':'a2'}]},{'dataCode':'500407','dataType':40,'storageList':[{'name':'outside_area'}]}], 'mapAreaList':[{'areaName':'area_a','isDoor':False,'allPoints':outer.area_members},{'areaName':'door','isDoor':True}]}}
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

    def test_area_modifies_each_unique_member_once(self):
        self.assertEqual(self.send(name='area_a',kind='area').status_code,200)
        self.assertEqual(self.modified,[[{'name':'a1','carrierId':'1'}],[{'name':'a2','carrierId':'1'}]])
        self.assertEqual(self.send(name='area_a',kind='area',action='out').status_code,200)
        self.assertEqual(self.modified[-2:],[[{'name':'a1','carrierId':None}],[{'name':'a2','carrierId':None}]])

    def test_invalid_requests_never_modify_upstream(self):
        for values in [{'sample':True},{'name':'500403'},{'name':'door','kind':'area'},{'name':'area_a','kind':'workbench'},{'action':'invalid'},{'kind':'invalid'}]:
            self.assertEqual(self.send(**values).status_code,400)
        self.assertEqual(self.modified,[])
        response=self.client.post('/api/storage/modify',json={},headers={'Origin':'https://other.example'})
        self.assertEqual(response.status_code,403)

    def test_area_rejections_report_all_failed_without_retry(self):
        self.reject=True
        response=self.send(name='area_a',kind='area')
        self.assertEqual(response.status_code,400)
        self.assertIn('거부',response.json['error'])
        self.assertEqual(len(self.modified),2)
        self.assertEqual(response.json['succeeded'],[])
        self.assertEqual([r['name'] for r in response.json['failed']],['a1','a2'])

    def test_timeout_reports_uncertainty_without_retry(self):
        self.fail=True
        response=self.send()
        self.assertEqual(response.status_code,502)
        self.assertIn('자동 재전송하지 않았습니다',response.json['error'])
        self.assertEqual(len(self.modified),1)

    def test_area_partial_failure_keeps_successes_and_reports_failed_member(self):
        self.reject_names={'a2'}
        result=self.send(name='area_a',kind='area')
        self.assertEqual(result.status_code,207)
        self.assertFalse(result.json['ok'])
        self.assertEqual(result.json['succeeded'],['a1'])
        self.assertEqual([r['name'] for r in result.json['failed']],['a2'])
        self.assertEqual(len(self.modified),2)

    def test_area_timeout_stops_and_reports_unattempted_members(self):
        self.fail_names={'a1'}
        result=self.send(name='area_a',kind='area')
        self.assertEqual(result.status_code,502)
        self.assertEqual(result.json['succeeded'],[])
        self.assertEqual([r['name'] for r in result.json['uncertain']],['a1'])
        self.assertEqual(result.json['pending'],['a2'])
        self.assertEqual(len(self.modified),1)

    def test_area_without_allpoints_queries_members_by_area_name(self):
        self.area_members=None
        result=self.send(name='area_a',kind='area')
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.modified,[[{'name':'a2','carrierId':'1'}]])

    def test_invalid_or_empty_area_sends_no_writes(self):
        for members in ['[]','["a1","missing"]']:
            self.area_members=members
            self.assertEqual(self.send(name='area_a',kind='area').status_code,400)
        self.assertEqual(self.modified,[])

    def test_area_node_ids_are_resolved_to_storage_names(self):
        self.area_members='["500403","a1","500405"]'
        self.assertEqual(self.send(name='area_a',kind='area').status_code,200)
        self.assertEqual(self.modified,[[{'name':'a1','carrierId':'1'}],[{'name':'a2','carrierId':'1'}]])
