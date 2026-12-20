/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * Test helper for the decoder oracles (tests/oracle*.py).
 *
 * xxvis_dump [options] <image> <out.raw> [frame|first|codec]
 *   Decodes one frame and writes "W H\n" followed by W*H*4 RGBA bytes.
 *   Prints one line:
 *     codec W H frames canvasW canvasH x y delay_ms dispose info_frames has_alpha
 *   The optional third argument is a frame number (default 0), "first" (load
 *   only the first frame), or a codec id / extension (skips detection, for
 *   formats without a magic).
 * Options:
 *   --frame N     dump raw frame N
 *   --compose N   frame N as shown (xxvis_frame_pixels): an animation composed up to
 *                 frame N on the logical canvas, a still frame unchanged at its own size
 *   --frames      write every frame, one "W H\n" + RGBA block after the other
 *   --props       print the metadata properties after the info line
 * Other modes:
 *   xxvis_dump --damaged <file>...  load and free every file (crash/hang probe)
 *   xxvis_dump --type <file>        print xxfclib's detected file type
 *   xxvis_dump --type-list <list>   print "type<TAB>path" for every path in <list>
 *                                   (one path per line, UTF-8; output flushed per file)
 * Exit 0 ok, 1 usage / output error, 2 load failed, 3 no such frame.
 */

#include "xxfclib/formats/image/xx_image.h"
#include "xxfclib/formats/xx_format.h"
#include "xxfclib/io/xx_io.h"
#include "xxvis/xxvis.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int dump_is_number(const char *s)
{
    if (!s || !*s) return 0;
    for (; *s; ++s) {
        if (*s < '0' || *s > '9') return 0;
    }
    return 1;
}

static void dump_usage(void)
{
    fprintf(stderr, "usage: xxvis_dump [--frame N | --compose N] [--frames] [--props] <image> <out.raw> [frame|first|codec]\n"
                    "       xxvis_dump --damaged <file>...\n"
                    "       xxvis_dump --type <file>\n"
                    "       xxvis_dump --type-list <list>\n");
}

static int dump_write(const char *path, const uint8_t *rgba, uint32_t w, uint32_t h, int append)
{
    FILE *f = fopen(path, append ? "ab" : "wb");
    if (!f) return 0;
    fprintf(f, "%u %u\n", w, h);
    fwrite(rgba, 4, (size_t)w * h, f);
    fclose(f);
    return 1;
}

int main(int argc, char **argv)
{
    xx_image img;
    xx_image_status st;
    xx_image_load_options options;
    const xx_image_codec *codec = NULL;
    size_t frame_idx = 0;
    bool compose = false;
    bool all_frames = false;
    bool show_props = false;
    int argi = 1;

    if (argc >= 2 && strcmp(argv[1], "--damaged") == 0) {
        for (int i = 2; i < argc; ++i) {
            st = xx_image_load_file(argv[i], NULL, NULL, &img);
            (void)st;
            xx_image_free(&img);
        }
        return 0;
    }
    if (argc == 3 && strcmp(argv[1], "--type-list") == 0) {
        static char line[4096];
        FILE *list = fopen(argv[2], "rb");
        if (!list) return 1;
        while (fgets(line, (int)sizeof(line), list)) {
            size_t n = strlen(line);
            xx_io_device *dev;
            while (n && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = 0;
            if (!n) continue;
            dev = xx_io_file_open(line, "rb");
            printf("%s\t%s\n", dev ? xx_format_file_type_to_string(xx_format_get_file_type_device(dev)) : "OPEN_FAILED", line);
            fflush(stdout);
            if (dev) xx_io_close(dev);
        }
        fclose(list);
        return 0;
    }
    if (argc == 3 && strcmp(argv[1], "--type") == 0) {
        xx_io_device *dev = xx_io_file_open(argv[2], "rb");
        if (!dev) return 1;
        printf("%s\n", xx_format_file_type_to_string(xx_format_get_file_type_device(dev)));
        xx_io_close(dev);
        return 0;
    }

    xx_image_load_options_init(&options);
    while (argi < argc && argv[argi][0] == '-' && argv[argi][1] == '-') {
        if (strcmp(argv[argi], "--frame") == 0 && argi + 1 < argc) {
            frame_idx = (size_t)strtoul(argv[++argi], NULL, 10);
            compose = false;
        } else if (strcmp(argv[argi], "--compose") == 0 && argi + 1 < argc) {
            frame_idx = (size_t)strtoul(argv[++argi], NULL, 10);
            compose = true;
        } else if (strcmp(argv[argi], "--frames") == 0) {
            all_frames = true;
        } else if (strcmp(argv[argi], "--props") == 0) {
            show_props = true;
        } else {
            dump_usage();
            return 1;
        }
        ++argi;
    }
    if (argc - argi != 2 && argc - argi != 3) {
        dump_usage();
        return 1;
    }
    if (argc - argi == 3) {
        const char *extra = argv[argi + 2];
        if (dump_is_number(extra)) {
            frame_idx = (size_t)strtoul(extra, NULL, 10);
        } else if (strcmp(extra, "first") == 0) {
            options.first_frame_only = true;
        } else {
            codec = xx_image_codec_find(extra);
            if (!codec) {
                printf("ERROR unknown codec %s\n", extra);
                return 2;
            }
        }
    }

    st = xx_image_load_file(argv[argi], codec, &options, &img);
    if (st != XX_IMAGE_OK) {
        printf("ERROR %s\n", xx_image_status_string(st));
        xx_image_free(&img);
        return 2;
    }
    if (img.frame_count == 0 || frame_idx >= img.frame_count) {
        printf("ERROR no frame %u (%u frames)\n", (unsigned)frame_idx, (unsigned)img.frame_count);
        xx_image_free(&img);
        return 3;
    }

    {
        const xx_image_frame *fr = &img.frames[frame_idx];
        /* --compose: an animation frame on the logical screen, a still frame at its own size */
        bool screen = compose && xxvis_is_animation(&img);
        uint32_t cw = img.width ? img.width : img.frames[0].width;
        uint32_t ch = img.height ? img.height : img.frames[0].height;
        uint32_t ow = screen ? cw : fr->width;
        uint32_t oh = screen ? ch : fr->height;
        printf("%s %u %u %u %u %u %d %d %u %u %u %u\n", img.info.codec, ow, oh, (unsigned)img.frame_count,
               img.width, img.height, fr->x, fr->y, fr->delay_ms, fr->dispose,
               img.info.frame_count, (unsigned)img.info.has_alpha);
    }

    if (compose) {
        uint32_t w = 0, h = 0;
        uint8_t *rgba = xxvis_frame_pixels(&img, frame_idx, &w, &h);
        int ok;
        if (!rgba) {
            printf("ERROR compose failed\n");
            xx_image_free(&img);
            return 2;
        }
        ok = dump_write(argv[argi + 1], rgba, w, h, 0);
        free(rgba);
        if (!ok) {
            xx_image_free(&img);
            return 1;
        }
    } else if (all_frames) {
        for (size_t i = 0; i < img.frame_count; ++i) {
            if (!dump_write(argv[argi + 1], img.frames[i].rgba, img.frames[i].width, img.frames[i].height, i != 0)) {
                xx_image_free(&img);
                return 1;
            }
        }
    } else {
        const xx_image_frame *fr = &img.frames[frame_idx];
        if (!dump_write(argv[argi + 1], fr->rgba, fr->width, fr->height, 0)) {
            xx_image_free(&img);
            return 1;
        }
    }

    if (show_props) {
        char val[256];
        for (size_t i = 0; i < img.prop_count; ++i) {
            xx_image_prop_format(&img.props[i], val, sizeof(val));
            printf("PROP\t%s\t%s\t%s\n", img.props[i].group ? img.props[i].group : "",
                   img.props[i].key ? img.props[i].key : "", val);
        }
    }
    xx_image_free(&img);
    return 0;
}
