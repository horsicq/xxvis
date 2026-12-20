/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * Test helper for the encoder checks (tests/oracle_fu_codecs.py).
 *
 * xxvis_save_frames [--ascii] [--frame N] <image> <out> [codec]
 *   Loads every frame of <image> and saves it to <out> with the codec of the
 *   output extension (or the given codec id).  Without --frame every frame is
 *   written (options->all_frames); with it only frame N.
 *   Prints "<in codec> <frames> -> <out codec>".
 * Exit 0 ok, 1 usage, 2 load failed, 3 save failed.
 */

#include "xxfclib/formats/image/xx_image.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
    xx_image img;
    xx_image_save_options so;
    xx_image_status st;
    const xx_image_codec *codec;
    int argi = 1;
    xx_image_save_options_init(&so);
    so.all_frames = true;
    while (argi < argc && argv[argi][0] == '-' && argv[argi][1] == '-') {
        if (!strcmp(argv[argi], "--ascii")) {
            so.ascii = true;
        } else if (!strcmp(argv[argi], "--frame") && argi + 1 < argc) {
            so.all_frames = false;
            so.frame = (size_t)strtoul(argv[++argi], NULL, 10);
        } else {
            argi = argc;
        }
        ++argi;
    }
    if (argc - argi < 2 || argc - argi > 3) {
        fprintf(stderr, "usage: xxvis_save_frames [--ascii] [--frame N] <image> <out> [codec]\n");
        return 1;
    }
    st = xx_image_load_file(argv[argi], NULL, NULL, &img);
    if (st != XX_IMAGE_OK) {
        fprintf(stderr, "load failed: %s\n", xx_image_status_string(st));
        xx_image_free(&img);
        return 2;
    }
    codec = argc - argi == 3 ? xx_image_codec_find(argv[argi + 2]) : xx_image_codec_for_path(argv[argi + 1]);
    st = codec ? xx_image_save_file(&img, argv[argi + 1], codec, &so) : XX_IMAGE_ERR_ARGUMENT;
    if (st != XX_IMAGE_OK) {
        fprintf(stderr, "save failed: %s\n", xx_image_status_string(st));
        xx_image_free(&img);
        return 3;
    }
    printf("%s %u -> %s\n", img.info.codec, (unsigned)img.frame_count, xx_image_codec_id(codec));
    xx_image_free(&img);
    return 0;
}
