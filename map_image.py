"""Render monochrome SLAM pixels without an opaque rectangular backdrop."""
from PIL import Image, ImageChops


def transparent_slam(image):
    rgb = image.convert('RGB')
    r, g, b = rgb.split()
    try:
        if ImageChops.difference(r, g).getbbox() or ImageChops.difference(r, b).getbbox():
            return image.convert('RGBA')
        alpha = ImageChops.invert(r)
        if 'A' in image.getbands():
            original_alpha = image.getchannel('A')
            combined = ImageChops.multiply(alpha, original_alpha)
            alpha.close()
            original_alpha.close()
            alpha = combined
        result = Image.new('RGBA', image.size, (0, 0, 0, 0))
        result.putalpha(alpha)
        alpha.close()
        return result
    finally:
        rgb.close()
        r.close(); g.close(); b.close()
