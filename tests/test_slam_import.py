import io
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from PIL import Image
from app import create_app
from slam_import import decode_slam_zip


def archive(text, name='inflation_map.txt'):
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as output:
        output.writestr(name,text)
    return buffer.getvalue()


MAP='tms 123 ver 1 ori -7467 4031 h_rto 40 h_size 2 2\r\nh_dt\r\n0 254\r\n100 0\r\nrf_num 0\r\n'


class SlamImportTests(unittest.TestCase):
    def test_grid_conversion_resolution_and_orientation(self):
        image,metadata=decode_slam_zip(archive(MAP))
        with image:
            self.assertEqual(image.size,(2,2))
            self.assertEqual(image.mode,'RGBA')
            self.assertEqual(image.getpixel((0,0)),(0,0,0,100))
            self.assertEqual(image.getpixel((1,0)),(0,0,0,0))
            self.assertEqual(image.getpixel((0,1)),(0,0,0,0))
            self.assertEqual(image.getpixel((1,1)),(0,0,0,254))
        self.assertEqual(metadata['resolution'],.04)
        self.assertEqual(metadata['sourceOrigin'],[-7467,4031])
        self.assertEqual((metadata['baseOriginX'],metadata['baseOriginY']),(-7.467,4.031))
        self.assertEqual((metadata['originX'],metadata['originY']),(0,0))

    def test_malformed_maps_and_oversize_data_rejected(self):
        for text in [MAP.replace('2 2','3 2'),MAP.replace('0 254','0 999'),MAP.replace('h_rto 40','h_rto 0'),MAP.replace('h_size 2 2','h_size 100000 100000'),MAP.replace('h_dt','other')]:
            with self.assertRaises(ValueError):decode_slam_zip(archive(text))
        with self.assertRaises(ValueError):decode_slam_zip(b'not a zip')
        with patch('slam_import.MAX_UNPACKED',16):
            with self.assertRaises(ValueError):decode_slam_zip(archive(MAP))

    def test_upload_returns_png_and_saves_alignment_without_overwriting_server(self):
        with tempfile.TemporaryDirectory() as directory:
            client=create_app(directory).test_client()
            client.post('/api/settings',json={'host':'example.local','originX':23})
            result=client.post('/api/background',data={'file':(io.BytesIO(archive(MAP)),'map.zip')})
            self.assertEqual(result.status_code,200,result.json)
            self.assertEqual(result.json['settings']['host'],'example.local')
            self.assertEqual(result.json['settings']['resolution'],.04)
            self.assertEqual(client.get('/api/settings').json['originX'],0)
            self.assertEqual(client.get('/api/settings').json['originY'],0)
            self.assertEqual(result.json['settings']['baseOriginX'],-7.467)
            self.assertEqual(result.json['settings']['baseOriginY'],4.031)
            edited=client.post('/api/settings',json={'originX':1.5,'originY':-2,'baseOriginX':999}).json
            self.assertEqual((edited['originX'],edited['originY']),(1.5,-2))
            self.assertEqual((edited['baseOriginX'],edited['baseOriginY']),(-7.467,4.031))
            with client.get('/api/background') as response:
                original=response.data
                with Image.open(io.BytesIO(original)) as image:self.assertEqual(image.size,(2,2))
            invalid=client.post('/api/background',data={'file':(io.BytesIO(archive('bad')),'broken.zip')})
            self.assertEqual(invalid.status_code,400)
            with client.get('/api/background') as response:self.assertEqual(response.data,original)
            self.assertEqual(client.get('/api/settings').json['resolution'],.04)

    def test_source_origin_cleared_when_replacing_with_plain_image_or_deleting(self):
        with tempfile.TemporaryDirectory() as directory:
            client=create_app(directory).test_client()
            def upload_zip():
                client.post('/api/background',data={'file':(io.BytesIO(archive(MAP)),'map.zip')})
            upload_zip()
            buffer=io.BytesIO()
            with Image.new('RGB',(2,2),'white') as image:image.save(buffer,format='PNG')
            result=client.post('/api/background',data={'file':(io.BytesIO(buffer.getvalue()),'map.png')})
            self.assertEqual(result.status_code,200)
            self.assertEqual((result.json['settings']['baseOriginX'],result.json['settings']['baseOriginY']),(0,0))
            upload_zip()
            client.delete('/api/background')
            cfg=client.get('/api/settings').json
            self.assertEqual((cfg['baseOriginX'],cfg['baseOriginY']),(0,0))

    def test_ui_removed_panels_keep_runtime_nodes_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            html=create_app(directory).test_client().get('/').get_data(as_text=True)
        self.assertNotIn('<footer>',html)
        self.assertNotIn('class="canvas-help"',html)
        self.assertNotIn('>LAYERS<',html)
        self.assertNotIn('ROS 지도는',html)
        self.assertIn('accept=".zip,',html)
        self.assertIn('<div hidden aria-hidden="true">',html)
        for ident in ['point-count','line-count','robot-status','storage-status','show-background','show-areas','show-robots']:
            self.assertEqual(html.count('id="'+ident+'"'),1)
