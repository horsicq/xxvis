/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis_dump <image> <out.raw>: decodes frame 0 and writes "W H\n" followed by
 * W*H*4 RGBA bytes; prints the codec id.  Exit 0 ok, 2 load failed.
 * Used by tests/oracle.py to compare against Pillow.
 */

#include "xxfclib/formats/image/xx_image.h"

#include <stdio.h>

int main(int argc, char **argv)
{
    xx_image img;
    xx_image_status st;
    FILE *f;
    if (argc != 3) {
        fprintf(stderr, "usage: xxvis_dump <image> <out.raw>\n");
        return 1;
    }
    st = xx_image_load_file(argv[1], NULL, NULL, &img);
    if (st != XX_IMAGE_OK) {
        printf("ERROR %s\n", xx_image_status_string(st));
        xx_image_free(&img);
        return 2;
    }
    printf("%s %u %u %u\n", img.info.codec, img.frames[0].width, img.frames[0].height, (unsigned)img.frame_count);
    f = fopen(argv[2], "wb");
    if (!f) return 1;
    fprintf(f, "%u %u\n", img.frames[0].width, img.frames[0].height);
    fwrite(img.frames[0].rgba, 4, (size_t)img.frames[0].width * img.frames[0].height, f);
    fclose(f);
    xx_image_free(&img);
    return 0;
}
