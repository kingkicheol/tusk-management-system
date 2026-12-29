import tempfile
import unittest
from unittest.mock import patch

from app import create_app


class DeploymentSampleTests(unittest.TestCase):
    def test_deployment_has_no_demo_route_or_button_and_reports_no_connection(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'TMS_ENABLE_SAMPLE':'0'}):
            client=create_app(directory).test_client()
            html=client.get('/').get_data(as_text=True)
            self.assertIn('서버 연결 없음',html)
            self.assertNotIn('샘플 작업장',html)
            self.assertNotIn('id="demo"',html)
            self.assertEqual(client.get('/api/demo').status_code,404)
            self.assertFalse(client.get('/api/settings').json['sampleEnabled'])
            client.post('/api/settings',json={'sampleEnabled':True,'host':''})
            self.assertFalse(client.get('/api/settings').json['sampleEnabled'])

    def test_local_development_retains_sample_route(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'TMS_ENABLE_SAMPLE':'1'}):
            client=create_app(directory).test_client()
            self.assertIn('id="demo"',client.get('/').get_data(as_text=True))
            self.assertEqual(client.get('/api/demo').status_code,200)
            self.assertTrue(client.get('/api/settings').json['sampleEnabled'])
