/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis_dump_frames <image> <out.raw> [codec]
 *   Decodes every frame and writes "N\n" then, per frame, "W H DELAY\n" and
 *   W*H*4 RGBA bytes.  Prints "<codec> <frames> <w> <h>".  When detection
 *   finds no codec the codec for the file extension is used (formats with no
 *   magic).  Exit 0 ok, 2 load failed.
 *
 * xxvis_dump_frames --fuzz <image> <seed> <count> [codec]
 *   Damaged-input pass in one process: the file truncated at 64 points and
 *   <count> copies with 1..8 random bytes changed (fixed seed) are decoded;
 *   prints the number of cases and the slowest one.  A crash or a hang shows
 *   up as a non-zero exit / timeout of the process.
 *
 * Used by tests/oracle_misc.py.
 */

#include "xxfclib/formats/image/xx_image.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static unsigned char *read_all(const char *path, size_t *size)
{
    FILE *f = fopen(path, "rb");
    unsigned char *d;
    long n;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n <= 0) {
        fclose(f);
        return NULL;
    }
    d = (unsigned char *)malloc((size_t)n);
    if (d && fread(d, 1, (size_t)n, f) != (size_t)n) {
        free(d);
        d = NULL;
    }
    fclose(f);
    *size = (size_t)n;
    return d;
}

static const xx_image_codec *pick_codec(const unsigned char *d, size_t n, const char *path, const char *name)
{
    const xx_image_codec *c;
    if (name) return xx_image_codec_find(name);
    c = xx_image_codec_detect(d, n);
    if (!c) c = xx_image_codec_for_path(path);
    return c;
}

static unsigned long long g_rng = 88172645463325252ULL;

static unsigned long long rnd(void)
{
    g_rng ^= g_rng << 13;
    g_rng ^= g_rng >> 7;
    g_rng ^= g_rng << 17;
    return g_rng;
}

static double decode_once(const unsigned char *d, size_t n, const xx_image_codec *c)
{
    xx_image img;
    clock_t t0 = clock();
    xx_image_load_memory(d, n, c, NULL, &img);
    xx_image_free(&img);
    return (double)(clock() - t0) / CLOCKS_PER_SEC;
}

static int fuzz(const char *path, unsigned long long seed, unsigned count, const char *name)
{
    size_t n = 0, i;
    unsigned char *d = read_all(path, &n), *w;
    const xx_image_codec *c;
    double worst = 0.0, t;
    unsigned cases = 0;
    if (!d) return 1;
    c = pick_codec(d, n, path, name);
    if (!c) {
        printf("no codec\n");
        return 2;
    }
    w = (unsigned char *)malloc(n);
    if (!w) return 1;
    g_rng = seed ? seed : 1;
    for (i = 0; i < 64; ++i) {
        size_t cut = (size_t)((unsigned long long)n * i / 64);
        unsigned char *p = (unsigned char *)malloc(cut ? cut : 1);
        if (!p) return 1;
        memcpy(p, d, cut);
        t = decode_once(p, cut, c);
        if (t > worst) worst = t;
        free(p);
        ++cases;
    }
    for (i = 0; i < count; ++i) {
        unsigned k, flips = 1 + (unsigned)(rnd() % 8);
        memcpy(w, d, n);
        for (k = 0; k < flips; ++k) {
            size_t at = (size_t)(rnd() % n);
            /* bias towards the header where the structure lives */
            if (rnd() & 1) at = (size_t)(rnd() % (n < 256 ? n : 256));
            w[at] = (unsigned char)rnd();
        }
        t = decode_once(w, n, c);
        if (t > worst) worst = t;
        ++cases;
    }
    printf("fuzz %s cases %u worst %.3f s\n", xx_image_codec_id(c), cases, worst);
    free(w);
    free(d);
    return 0;
}

int main(int argc, char **argv)
{
    xx_image img;
    xx_image_status st;
    FILE *f;
    size_t n = 0, i;
    unsigned char *d;
    const xx_image_codec *c;
    if (argc >= 5 && strcmp(argv[1], "--fuzz") == 0) return fuzz(argv[2], strtoull(argv[3], NULL, 10), (unsigned)strtoul(argv[4], NULL, 10), argc > 5 ? argv[5] : NULL);
    if (argc != 3 && argc != 4) {
        fprintf(stderr, "usage: xxvis_dump_frames <image> <out.raw> [codec]\n");
        return 1;
    }
    d = read_all(argv[1], &n);
    if (!d) {
        printf("ERROR read\n");
        return 2;
    }
    c = pick_codec(d, n, argv[1], argc == 4 ? argv[3] : NULL);
    st = xx_image_load_memory(d, n, c, NULL, &img);
    free(d);
    if (st != XX_IMAGE_OK) {
        printf("ERROR %s (%s)\n", xx_image_status_string(st), c ? xx_image_codec_id(c) : "no codec");
        xx_image_free(&img);
        return 2;
    }
    printf("%s %u %u %u\n", img.info.codec, (unsigned)img.frame_count, img.frames[0].width, img.frames[0].height);
    f = fopen(argv[2], "wb");
    if (!f) return 1;
    fprintf(f, "%u\n", (unsigned)img.frame_count);
    for (i = 0; i < img.frame_count; ++i) {
        const xx_image_frame *fr = &img.frames[i];
        fprintf(f, "%u %u %u\n", fr->width, fr->height, fr->delay_ms);
        fwrite(fr->rgba, 4, (size_t)fr->width * fr->height, f);
    }
    fclose(f);
    xx_image_free(&img);
    return 0;
}
