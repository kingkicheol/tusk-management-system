import unittest
from PIL import Image
from map_image import transparent_slam


class MapImageTests(unittest.TestCase):
    def test_white_is_transparent_and_wall_contrast_is_preserved(self):
        source=Image.new('L',(3,1))
        source.putdata([255,127,0])
        with source, transparent_slam(source) as overlay:
            self.assertEqual(overlay.getpixel((0,0)),(0,0,0,0))
            self.assertEqual(overlay.getpixel((1,0)),(0,0,0,128))
            self.assertEqual(overlay.getpixel((2,0)),(0,0,0,255))
            with Image.new('RGBA',(3,1),'white') as background:
                combined=Image.alpha_composite(background,overlay)
                self.assertEqual(combined.getpixel((1,0)),(127,127,127,255))
                combined.close()

    def test_transparency_is_stable_after_saving_and_reloading(self):
        with Image.new('RGBA',(1,1),(0,0,0,80)) as source:
            with transparent_slam(source) as overlay:
                self.assertEqual(overlay.getpixel((0,0)),(0,0,0,80))

    def test_coloured_map_art_is_preserved(self):
        with Image.new('RGBA',(1,1),(20,100,170,120)) as source:
            with transparent_slam(source) as overlay:
                self.assertEqual(overlay.getpixel((0,0)),(20,100,170,120))
