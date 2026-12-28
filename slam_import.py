"""Decode the TUSK inflation-map text grid inside an uploaded ZIP."""
import io
import math
import re
import zipfile

from PIL import Image
from map_image import transparent_slam

MAX_UNPACKED = 64 * 1024 * 1024
MAX_PIXELS = 16_000_000


def decode_slam_zip(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if sum(e.file_size for e in entries) > MAX_UNPACKED:
                raise ValueError('ZIP의 압축 해제 크기는 64MB 이하로 사용하세요.')
            candidates = [e for e in entries if not e.is_dir() and e.filename.lower().endswith('.txt') and not e.filename.startswith('__MACOSX/')]
            if len(candidates) != 1:
                raise ValueError('ZIP 안에는 TUSK 지도 TXT 파일 하나가 필요합니다.')
            entry = candidates[0]
            if entry.flag_bits & 1:
                raise ValueError('암호화된 ZIP은 지원하지 않습니다.')
            with archive.open(entry) as stream:
                data = stream.read(MAX_UNPACKED + 1)
            if len(data) > MAX_UNPACKED:
                raise ValueError('지도 데이터가 너무 큽니다.')
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError('ZIP을 읽을 수 없습니다. TUSK 지도 ZIP 파일을 확인하세요.') from exc
    try:
        text = io.StringIO(data.decode('utf-8-sig'))
    except UnicodeDecodeError as exc:
        raise ValueError('지도 TXT는 UTF-8 형식이어야 합니다.') from exc
    header = text.readline().strip()
    size = re.search(r'\bh_size\s+(\d+)\s+(\d+)\b', header)
    ratio = re.search(r'\bh_rto\s+([\d.]+)\b', header)
    origin = re.search(r'\bori\s+(-?\d+)\s+(-?\d+)\b', header)
    if not header.startswith('tms ') or not size or not ratio or not origin:
        raise ValueError('지원하는 TUSK inflation 지도 헤더가 아닙니다.')
    width, height = map(int, size.groups())
    resolution = float(ratio[1]) / 1000
    if width < 1 or height < 1 or width * height > MAX_PIXELS or not math.isfinite(resolution) or resolution <= 0:
        raise ValueError('지도 크기 또는 해상도가 올바르지 않습니다. 최대 1,600만 픽셀입니다.')
    marker = text.readline().strip()
    if marker != 'h_dt':
        raise ValueError('h_dt 지도 격자를 찾을 수 없습니다.')
    pixels = bytearray(width * height)
    for row in range(height):
        values = text.readline().split()
        if len(values) != width:
            raise ValueError(f'지도 {row+1}행의 픽셀 수가 헤더와 다릅니다.')
        try:
            numbers = [int(v) for v in values]
            if any(v < 0 or v > 255 for v in numbers):
                raise ValueError()
        except ValueError as exc:
            raise ValueError('지도 격자는 0~255 정수여야 합니다.') from exc
        pixels[row*width:(row+1)*width] = bytes(255-v for v in numbers)
    # h_dt rows grow toward +Y. PNG rows grow downwards, so flip before rendering.
    with Image.frombytes('L', (width, height), bytes(pixels)) as grid:
        with grid.transpose(Image.Transpose.FLIP_TOP_BOTTOM) as flipped:
            image = transparent_slam(flipped)
    # Source origin is in mm; manual offsets remain independent, in metres.
    source_origin = list(map(int, origin.groups()))
    return image, dict(resolution=resolution, baseOriginX=source_origin[0]/1000,
                       baseOriginY=source_origin[1]/1000, originX=0.0, originY=0.0, rotation=0.0,
                       width=width, height=height, sourceOrigin=source_origin, source='tusk-inflation-zip')
