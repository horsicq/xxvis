/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis unit tests: round trips through every codec that can save, the
 * property helpers, quantisation, detection, error paths and frame composition.
 */

#include "xxfclib/formats/image/xx_image_codec.h"
#include "xxvis/xxvis.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_fail;
#define CHECK(c)                                                         \
    do {                                                                 \
        if (!(c)) {                                                      \
            fprintf(stderr, "%s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #c); \
            ++g_fail;                                                    \
        }                                                                \
    } while (0)

/* kind 0: opaque, few colours; 1: opaque gradient; 2: alpha gradient; 3: black and white */
static void make(xx_image *img, uint32_t w, uint32_t h, int kind)
{
    xx_image_create(img, w, h);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x) {
            uint8_t *p = img->frames[0].rgba + ((size_t)y * w + x) * 4;
            switch (kind) {
            case 0: {
                static const uint8_t pal[6][3] = {{255, 0, 0}, {0, 255, 0}, {0, 0, 255}, {255, 255, 255}, {0, 0, 0}, {128, 64, 32}};
                memcpy(p, pal[(x / 3 + y / 2) % 6], 3);
                p[3] = 255;
                break;
            }
            case 1:
                p[0] = (uint8_t)(x * 255 / (w - 1));
                p[1] = (uint8_t)(y * 255 / (h - 1));
                p[2] = (uint8_t)((x + y) * 7);
                p[3] = 255;
                break;
            case 2:
                p[0] = (uint8_t)(x * 255 / (w - 1));
                p[1] = (uint8_t)(y * 255 / (h - 1));
                p[2] = (uint8_t)(x ^ y);
                p[3] = (uint8_t)((x * 3 + y * 5) & 255);
                break;
            default: {
                uint8_t v = ((x / 2 + y) & 1) ? 255 : 0;
                p[0] = p[1] = p[2] = v;
                p[3] = 255;
                break;
            }
            }
        }
}

static int max_diff(const xx_image_frame *a, const xx_image_frame *b, bool alpha)
{
    int m = 0;
    if (a->width != b->width || a->height != b->height) return 1000;
    for (size_t i = 0; i < (size_t)a->width * a->height * 4; ++i) {
        int d;
        if (!alpha && (i & 3) == 3) continue;
        d = abs((int)a->rgba[i] - (int)b->rgba[i]);
        if (d > m) m = d;
    }
    return m;
}

static void round_trip(const xx_image_codec *c)
{
    static const int kinds[4] = {0, 1, 2, 3};
    uint32_t flags = xx_image_codec_flags(c);
    for (int k = 0; k < 4; ++k) {
        xx_image src, back;
        xx_image_save_options so;
        uint8_t *data = NULL;
        size_t size = 0;
        xx_image_status st;
        int kind = kinds[k], d, tol;
        bool alpha;
        /* black-and-white formats: only the bilevel image is exact */
        bool bilevel = !strcmp(xx_image_codec_id(c), "xbm") || !strcmp(xx_image_codec_id(c), "wbmp");
        /* on/off transparency: partial alpha cannot survive */
        bool binary_alpha = !strcmp(xx_image_codec_id(c), "gif") || !strcmp(xx_image_codec_id(c), "xpm");
        if (bilevel && kind != 3) continue;
        /* odd sizes catch padding bugs */
        make(&src, 37, 23, kind);
        xx_image_save_options_init(&so);
        st = xx_image_save_memory(&src, c, &so, &data, &size);
        if (st != XX_IMAGE_OK) {
            fprintf(stderr, "  %s: save kind %d failed: %s\n", xx_image_codec_id(c), kind, xx_image_status_string(st));
            ++g_fail;
            xx_image_free(&src);
            continue;
        }
        CHECK(xx_image_codec_detect(data, size) == c || xx_image_codec_detect(data, size) != NULL);
        st = xx_image_load_memory(data, size, c, NULL, &back);
        if (st != XX_IMAGE_OK || !back.frame_count) {
            fprintf(stderr, "  %s: load kind %d failed: %s\n", xx_image_codec_id(c), kind, xx_image_status_string(st));
            ++g_fail;
        } else {
            alpha = (flags & XX_IMAGE_CODEC_ALPHA) != 0;
            tol = (flags & XX_IMAGE_CODEC_LOSSY) ? 48 : 0;
            if ((flags & XX_IMAGE_CODEC_INDEXED) && kind == 1) tol = 24; /* > 256 colours: quantised */
            if ((flags & XX_IMAGE_CODEC_INDEXED) && kind == 2) tol = 64;
            if (kind == 2 && binary_alpha) {
                d = 0; /* loads, size checked below; pixels not comparable */
                CHECK(back.frames[0].width == 37 && back.frames[0].height == 23);
            } else if (kind == 2 && !alpha) {
                /* compare against the frame composited onto black */
                xx_image ref;
                xx_image_copy(&ref, &src);
                for (size_t i = 0; i < (size_t)37 * 23; ++i) {
                    uint8_t *p = ref.frames[0].rgba + i * 4;
                    for (int ch = 0; ch < 3; ++ch) p[ch] = (uint8_t)(p[ch] * p[3] / 255);
                    p[3] = 255;
                }
                d = max_diff(&ref.frames[0], &back.frames[0], false);
                xx_image_free(&ref);
                if (tol < 2) tol = 2; /* rounding of the composite */
            } else
                d = max_diff(&src.frames[0], &back.frames[0], alpha || kind != 2);
            if (d > tol) {
                fprintf(stderr, "  %s: kind %d differs by %d (tolerance %d)\n", xx_image_codec_id(c), kind, d, tol);
                ++g_fail;
            }
            CHECK(back.info.codec[0] != 0);
        }
        xx_image_mem_free(data);
        xx_image_free(&src);
        xx_image_free(&back);
    }
    printf("  round trip %-10s ok\n", xx_image_codec_id(c));
}

static void test_props(void)
{
    xx_image img;
    char buf[64];
    const xx_image_property *p;
    xx_image_create(&img, 2, 2);
    CHECK(xx_image_add_prop_text(&img, "g", "name", "value") == XX_IMAGE_OK);
    CHECK(xx_image_add_prop_uint(&img, "g", "n", 42) == XX_IMAGE_OK);
    CHECK(xx_image_add_prop_bytes(&img, "ICC", "profile", "abc", 3) == XX_IMAGE_OK);
    p = xx_image_find_prop(&img, "g", "n");
    CHECK(p && p->v.u == 42);
    CHECK(p && xx_image_prop_format(p, buf, sizeof(buf)) == 2 && strcmp(buf, "42") == 0);
    p = xx_image_find_prop(&img, NULL, "profile");
    CHECK(p && p->size == 3 && xx_image_prop_format(p, buf, sizeof(buf)) && strcmp(buf, "<3 bytes>") == 0);
    {
        xx_image copy;
        CHECK(xx_image_copy(&copy, &img) == XX_IMAGE_OK);
        CHECK(copy.prop_count == 3 && copy.frame_count == 1);
        xx_image_free(&copy);
    }
    xx_image_free(&img);
    CHECK(img.frame_count == 0 && img.props == NULL);
}

static void test_quantize(void)
{
    xx_image img;
    uint8_t idx[64 * 64];
    uint32_t pal[256];
    uint32_t n;
    make(&img, 64, 64, 0);
    n = xx_image_quantize(&img.frames[0], 256, idx, pal);
    CHECK(n == 6);
    for (size_t i = 0; i < 64 * 64; ++i) CHECK(pal[idx[i]] == xx_image_get_rgba(img.frames[0].rgba + i * 4));
    xx_image_free(&img);
    make(&img, 64, 64, 2);
    n = xx_image_quantize(&img.frames[0], 16, idx, pal);
    CHECK(n == 16);
    xx_image_free(&img);
}

static void test_errors(void)
{
    xx_image img;
    static const uint8_t junk[16] = "not an image!!!";
    CHECK(xx_image_load_memory(junk, sizeof(junk), NULL, NULL, &img) == XX_IMAGE_ERR_FORMAT);
    xx_image_free(&img);
    CHECK(xx_image_load_memory(NULL, 0, NULL, NULL, &img) == XX_IMAGE_ERR_ARGUMENT);
    CHECK(xx_image_load_file("this file does not exist.bmp", NULL, NULL, &img) == XX_IMAGE_ERR_IO);
    /* truncations of a valid file must never crash */
    for (size_t ci = 0; ci < xx_image_codec_count(); ++ci) {
        const xx_image_codec *c = xx_image_codec_at(ci);
        xx_image src;
        uint8_t *data;
        size_t size;
        if (!xx_image_codec_can_save(c) || !xx_image_codec_can_load(c)) continue;
        make(&src, 19, 11, 2);
        if (xx_image_save_memory(&src, c, NULL, &data, &size) == XX_IMAGE_OK) {
            for (size_t cut = 0; cut < size; cut += (size / 97) + 1) {
                xx_image t;
                (void)xx_image_load_memory(data, cut ? cut : 1, c, NULL, &t);
                xx_image_free(&t);
            }
            /* flipped bytes */
            for (size_t i = 0; i < size; i += 3) {
                xx_image t;
                data[i] ^= 0x5A;
                (void)xx_image_load_memory(data, size, c, NULL, &t);
                xx_image_free(&t);
                data[i] ^= 0x5A;
            }
            xx_image_mem_free(data);
        }
        xx_image_free(&src);
    }
    {
        xx_image_load_options o;
        xx_image src;
        uint8_t *data;
        size_t size;
        make(&src, 100, 100, 1);
        CHECK(xx_image_save_memory(&src, xx_image_codec_find("bmp"), NULL, &data, &size) == XX_IMAGE_OK);
        xx_image_load_options_init(&o);
        o.max_pixels = 9999;
        CHECK(xx_image_load_memory(data, size, NULL, &o, &img) == XX_IMAGE_ERR_LIMIT);
        xx_image_free(&img);
        xx_image_mem_free(data);
        xx_image_free(&src);
    }
}

static void test_table(void)
{
    size_t loadable = 0, saveable = 0;
    for (size_t i = 0; i < xx_image_codec_count(); ++i) {
        const xx_image_codec *c = xx_image_codec_at(i);
        CHECK(c && c->id && c->name && c->extensions);
        CHECK(xx_image_codec_find(c->id) == c);
        loadable += xx_image_codec_can_load(c);
        saveable += xx_image_codec_can_save(c);
    }
    CHECK(xx_image_codec_for_path("C:\\dir.x\\photo.BMP") == xx_image_codec_find("bmp"));
    CHECK(xx_image_codec_for_path("noext") == NULL);
    printf("  %u codecs, %u load, %u save\n", (unsigned)xx_image_codec_count(), (unsigned)loadable, (unsigned)saveable);
}

/* two frames: 4 x 3 opaque red, then 2 x 2 half-transparent green at (1, 1) */
static void make_two(xx_image *img, bool animated, uint32_t blend)
{
    static const uint8_t red[4] = {255, 0, 0, 255}, green[4] = {0, 255, 0, 128};
    xx_image_frame *f;
    xx_image_init(img);
    f = xx_image_add_frame(img, 4, 3);
    CHECK(f != NULL);
    if (!f) return;
    for (size_t i = 0; i < 12; ++i) memcpy(f->rgba + i * 4, red, 4);
    f = xx_image_add_frame(img, 2, 2);
    CHECK(f != NULL);
    if (!f) return;
    for (size_t i = 0; i < 4; ++i) memcpy(f->rgba + i * 4, green, 4);
    f->x = 1;
    f->y = 1;
    f->blend = blend;
    img->width = 4;
    img->height = 3;
    img->info.is_animated = animated;
}

/* xxvis_frame_pixels / xxvis_compose_frame: stills unchanged, animations composed */
static void test_compose(void)
{
    xx_image img;
    uint8_t *p;
    uint32_t w = 0, h = 0;

    /* still (icon sizes, pages): frame 1 at its own size, never blended over frame 0 */
    make_two(&img, false, 0);
    CHECK(!xxvis_is_animation(&img));
    p = xxvis_frame_pixels(&img, 1, &w, &h);
    CHECK(p && w == 2 && h == 2 && memcmp(p, img.frames[1].rgba, 16) == 0);
    free(p);
    p = xxvis_frame_pixels(&img, 0, &w, &h);
    CHECK(p && w == 4 && h == 3 && memcmp(p, img.frames[0].rgba, 48) == 0);
    free(p);
    /* the screen-sized variant: the frame alone at its offset on a transparent screen */
    p = xxvis_compose_frame(&img, 1);
    CHECK(p != NULL);
    if (p) {
        static const uint8_t clear[4] = {0, 0, 0, 0};
        CHECK(memcmp(p, clear, 4) == 0);                          /* (0, 0): no red from frame 0 */
        CHECK(memcmp(p + (1 * 4 + 1) * 4, img.frames[1].rgba, 4) == 0); /* (1, 1): green unchanged */
        CHECK(memcmp(p + (2 * 4 + 3) * 4, clear, 4) == 0);
    }
    free(p);
    p = xxvis_compose_frame(&img, 0);
    CHECK(p && memcmp(p, img.frames[0].rgba, 48) == 0);
    free(p);
    xx_image_free(&img);

    /* animation: green alpha-over red */
    make_two(&img, true, 0);
    CHECK(xxvis_is_animation(&img));
    p = xxvis_frame_pixels(&img, 1, &w, &h);
    CHECK(p && w == 4 && h == 3);
    if (p) {
        const uint8_t *q = p + (1 * 4 + 1) * 4;
        CHECK(q[0] == 127 && q[1] == 128 && q[2] == 0 && q[3] == 255);
        CHECK(p[0] == 255 && p[1] == 0 && p[3] == 255);
    }
    free(p);
    xx_image_free(&img);

    /* animation with blend 1 (replace): the frame's pixels as stored */
    make_two(&img, true, 1);
    p = xxvis_compose_frame(&img, 1);
    CHECK(p && memcmp(p + (1 * 4 + 1) * 4, img.frames[1].rgba, 4) == 0 && p[0] == 255);
    free(p);
    xx_image_free(&img);

    /* one frame placed on a larger screen counts as an animation (one-frame GIF) */
    xx_image_init(&img);
    CHECK(xx_image_add_frame(&img, 2, 2) != NULL);
    img.width = 5;
    img.height = 4;
    if (img.frame_count) img.frames[0].x = 3;
    CHECK(xxvis_is_animation(&img));
    p = xxvis_frame_pixels(&img, 0, &w, &h);
    CHECK(p && w == 5 && h == 4);
    free(p);
    xx_image_free(&img);

    /* bad arguments */
    xx_image_init(&img);
    CHECK(!xxvis_is_animation(NULL) && !xxvis_is_animation(&img));
    CHECK(xxvis_frame_pixels(&img, 0, &w, &h) == NULL && xxvis_compose_frame(&img, 0) == NULL);
    CHECK(xxvis_frame_pixels(NULL, 0, &w, &h) == NULL && xxvis_compose_frame(NULL, 0) == NULL);
    make_two(&img, false, 0);
    CHECK(xxvis_frame_pixels(&img, 2, &w, &h) == NULL && xxvis_frame_pixels(&img, 0, NULL, &h) == NULL);
    xx_image_free(&img);
}

int main(void)
{
    printf("xxvis %s\n", xxvis_version());
    test_table();
    test_props();
    test_quantize();
    for (size_t i = 0; i < xx_image_codec_count(); ++i)
        if (xx_image_codec_can_save(xx_image_codec_at(i)) && xx_image_codec_can_load(xx_image_codec_at(i))) round_trip(xx_image_codec_at(i));
    test_errors();
    test_compose();
    if (g_fail) {
        printf("FAILED: %d check(s)\n", g_fail);
        return 1;
    }
    printf("all tests passed\n");
    return 0;
}
