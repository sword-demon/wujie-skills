"""Small standard-library helpers. No image transformations."""
import json
import os
import struct
import tempfile
from pathlib import Path


def write_json(path, value):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.wallpaper-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def image_info(data):
    """Inspect PNG/JPEG/WebP headers; this is not full decoding/visual QA."""
    mime, ext, width, height = None, None, None, None
    if len(data) >= 33 and data[:8] == b'\x89PNG\r\n\x1a\n' and data[12:16] == b'IHDR':
        mime, ext = 'image/png', '.png'
        width, height = struct.unpack('>II', data[16:24])
    elif data[:2] == b'\xff\xd8':
        mime, ext = 'image/jpeg', '.jpg'
        pos = 2
        while pos < len(data):
            if data[pos] != 255:
                pos += 1
                continue
            while pos < len(data) and data[pos] == 255:
                pos += 1
            if pos >= len(data):
                break
            marker = data[pos]
            pos += 1
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if pos + 2 > len(data):
                break
            length = int.from_bytes(data[pos:pos + 2], 'big')
            if length < 2 or pos + length > len(data):
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and length >= 8:
                height, width = struct.unpack('>HH', data[pos + 3:pos + 7])
                break
            pos += length
    elif len(data) >= 30 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        mime, ext = 'image/webp', '.webp'
        kind = data[12:16]
        if kind == b'VP8X':
            width = 1 + int.from_bytes(data[24:27], 'little')
            height = 1 + int.from_bytes(data[27:30], 'little')
        elif kind == b'VP8 ' and data[23:26] == b'\x9d\x01\x2a':
            width, height = struct.unpack('<HH', data[26:30])
            width, height = width & 16383, height & 16383
        elif kind == b'VP8L' and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], 'little')
            width, height = (bits & 16383) + 1, ((bits >> 14) & 16383) + 1
    if not width or not height:
        raise ValueError('无法识别有效PNG/JPEG/WebP尺寸；文件未通过头部检查')
    return {'mime': mime, 'extension': ext, 'width': width, 'height': height,
            'ratio': round(width / height, 6), 'bytes': len(data),
            'validation': 'header-only; visual inspection required'}


def read_image(path):
    path = Path(path)
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError('输入图片超过64MiB；请依模型限制处理')
    data = path.read_bytes()
    return data, image_info(data)
