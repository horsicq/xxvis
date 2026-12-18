/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 * Integration checks for the raw lane: explicit-memory vs path selection,
 * source retention, metadata omission, first-frame decode and pixel limits.
 * Run on an oracle fixture: xxvis_raw_options <codec-id> <fixture>.
 */
#include "xxfclib/formats/image/xx_image_codec.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int same_pixels(const xx_image *a, const xx_image *b)
{
    if (a->frame_count != b->frame_count) return 0;
    for (size_t i = 0; i < a->frame_count; ++i) {
        const xx_image_frame *x = a->frames + i, *y = b->frames + i;
        if (x->width != y->width || x->height != y->height ||
            memcmp(x->rgba, y->rgba, (size_t)x->width * x->height * 4)) return 0;
    }
    return 1;
}

int main(int argc, char **argv)
{
    const xx_image_codec *codec;
    xx_image path, memory, first, limited;
    xx_image_load_options o;
    xx_image_status st;
    uint64_t np;
    int ok = 0;
    if ((argc != 3 && argc != 4) || !(codec = xx_image_codec_find(argv[1]))) return 1;
    xx_image_init(&path); xx_image_init(&memory); xx_image_init(&first); xx_image_init(&limited);
    xx_image_load_options_init(&o);
    if (argc == 4 && !strcmp(argv[3], "--hard-limit")) {
        o.max_pixels = UINT64_MAX;
        st = xx_image_load_file(argv[2], codec, &o, &limited);
        ok = st == XX_IMAGE_ERR_LIMIT;
        goto finish;
    }
    o.keep_source = true;
    st = xx_image_load_file(argv[2], NULL, &o, &path);
    if (st != XX_IMAGE_OK || strcmp(path.info.codec, argv[1]) || !path.source || !path.frame_count) goto finish;
    np = (uint64_t)path.frames[0].width * path.frames[0].height;
    xx_image_load_options_init(&o);
    o.skip_metadata = true;
    st = xx_image_load_memory(path.source, path.source_size, codec, &o, &memory);
    if (st != XX_IMAGE_OK || memory.prop_count || !same_pixels(&path, &memory)) goto finish;
    o.first_frame_only = true;
    st = xx_image_load_memory(path.source, path.source_size, codec, &o, &first);
    if (st != XX_IMAGE_OK || first.frame_count != 1 || first.frames[0].width != path.frames[0].width ||
        first.frames[0].height != path.frames[0].height || memcmp(first.frames[0].rgba, path.frames[0].rgba, (size_t)np * 4)) goto finish;
    if (np > 1) {
        o.max_pixels = np - 1;
        st = xx_image_load_memory(path.source, path.source_size, codec, &o, &limited);
        if (st != XX_IMAGE_ERR_LIMIT) goto finish;
        xx_image_free(&limited);
    }
    if (path.frame_count > 1) {
        /* Each sequence must apply its budget to the decoded aggregate. */
        o.first_frame_only = false; o.max_pixels = np;
        st = xx_image_load_memory(path.source, path.source_size, codec, &o, &limited);
        if (st != XX_IMAGE_ERR_LIMIT) goto finish;
    }
    ok = 1;
finish:
    printf("%s %s\n", ok ? "PASS" : "FAIL", argv[2]);
    xx_image_free(&path); xx_image_free(&memory); xx_image_free(&first); xx_image_free(&limited);
    return !ok;
}
