# Copyright (c) 2026 hors<horsicq@gmail.com>
# SPDX-License-Identifier: MIT
"""Independent Pillow decode worker; always launched through layered_capped."""
import sys
from PIL import Image


def main():
    with Image.open(sys.argv[1]) as image:
        if image.width * image.height > 16777216:
            raise ValueError('reference pixel limit (16M)')
        # PSD opens on the merged image; its explicit seek API starts at layer 1.
        if image.mode.startswith('I;16') or image.mode == 'I':
            image = image.convert('I').point(lambda value: value / 256).convert('L')
        image = image.convert('RGBA')
        with open(sys.argv[2], 'wb') as stream:
            stream.write(('%d %d\n' % image.size).encode('ascii'))
            for y in range(0, image.height, 32):
                stream.write(image.crop((0, y, image.width, min(y + 32, image.height))).tobytes())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
