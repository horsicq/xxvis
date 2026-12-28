/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
/* Small exact-area fixtures; --pixels isolates sampling from argument checks. */
#include "xxvis/xxvis.h"
#include "xxfclib/formats/image/xx_image_codec.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks, failures, cases;
#define CHECK(c) do { ++checks; if (!(c)) { ++failures; if (failures <= 12) fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

/* Enumerate the entire source on an integer grid. This reference does not
 * share the resampler's floor/ceil bounds or floating-point accumulation. */
static uint64_t overlap(uint32_t source_pixel, uint32_t dest_pixel, uint32_t source, uint32_t dest)
{
    uint64_t a, b, c, d;
    if (dest >= source) return source_pixel == ((uint64_t)(2 * dest_pixel + 1) * source / (2 * dest));
    a = (uint64_t)source_pixel * dest;
    b = (uint64_t)(source_pixel + 1) * dest;
    c = (uint64_t)dest_pixel * source;
    d = (uint64_t)(dest_pixel + 1) * source;
    if (a < c) a = c;
    if (b > d) b = d;
    return b > a ? b - a : 0;
}

static void reference(const xx_image_frame *frame, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    for (uint32_t y = 0; y < dh; ++y) for (uint32_t x = 0; x < dw; ++x) {
        uint64_t total = 0, alpha = 0, rgb[3] = {0, 0, 0};
        uint8_t *out = dst + ((size_t)y * dw + x) * 4;
        for (uint32_t sy = 0; sy < frame->height; ++sy) for (uint32_t sx = 0; sx < frame->width; ++sx) {
            uint64_t w = overlap(sx, x, frame->width, dw) * overlap(sy, y, frame->height, dh);
            const uint8_t *p = frame->rgba + ((size_t)sy * frame->width + sx) * 4;
            if (!w) continue;
            total += w;
            alpha += w * p[3];
            for (unsigned c = 0; c < 3; ++c) rgb[c] += w * p[3] * p[c];
            if (dw >= frame->width && dh >= frame->height) memcpy(out, p, 4);
        }
        if (dw < frame->width || dh < frame->height) {
            out[3] = (uint8_t)((alpha + total / 2) / total);
            for (unsigned c = 0; c < 3; ++c) out[c] = out[3] ? (uint8_t)((rgb[c] + alpha / 2) / alpha) : 0;
        }
    }
}

static void check_scale(const xx_image *image, size_t index, uint32_t dw, uint32_t dh, const uint8_t *known)
{
    uint8_t output[512], expected[512], original[512];
    const xx_image_frame *frame = &image->frames[index];
    xx_image before, resized;
    xx_image_frame frame_before;
    size_t bytes = (size_t)dw * dh * 4, source_bytes = (size_t)frame->width * frame->height * 4;
    bool ok;
    ++cases;
    CHECK(bytes + 32 <= sizeof(output) && source_bytes <= sizeof(original));
    if (bytes + 32 > sizeof(output) || source_bytes > sizeof(original)) return;
    memcpy(&before, image, sizeof(before));
    memcpy(&frame_before, frame, sizeof(frame_before));
    memcpy(original, frame->rgba, source_bytes);
    memset(output, 0xa5, sizeof(output));
    reference(frame, expected, dw, dh);
    ok = xxvis_scale_frame(image, index, output + 16, dw, dh);
    CHECK(ok);
    CHECK(!memcmp(&before, image, sizeof(before)));
    CHECK(!memcmp(&frame_before, frame, sizeof(frame_before)));
    CHECK(!memcmp(original, frame->rgba, source_bytes));
    for (size_t i = 0; i < 16; ++i) CHECK(output[i] == 0xa5 && output[bytes + 16 + i] == 0xa5);
    CHECK(!memcmp(output + 16, expected, bytes));
    if (memcmp(output + 16, expected, bytes) && failures <= 12)
        fprintf(stderr, "scale %ux%u -> %ux%u (frame %zu) differs from exact area\n", frame->width, frame->height, dw, dh, index);
    if (known) CHECK(!memcmp(output + 16, known, bytes));
    /* Compare the stored rectangle to BOX on an independent still. Animation
     * offsets/disposal and other pages do not change scale_frame's input. */
    CHECK(xx_image_create(&resized, frame->width, frame->height) == XX_IMAGE_OK);
    if (resized.frame_count) {
        memcpy(resized.frames[0].rgba, original, source_bytes);
        CHECK(xxvis_resize(&resized, dw, dh, XXVIS_RESAMPLE_BOX) == XX_IMAGE_OK);
        CHECK(resized.frame_count == 1 && resized.frames[0].width == dw && resized.frames[0].height == dh);
        if (resized.frames[0].width == dw && resized.frames[0].height == dh) {
            CHECK(!memcmp(resized.frames[0].rgba, expected, bytes));
            CHECK(!memcmp(resized.frames[0].rgba, output + 16, bytes));
        }
    }
    xx_image_free(&resized);
}

static void check_known(void)
{
    static const uint8_t symmetric[] = {0, 0, 0, 255, 255, 255, 255, 255, 0, 0, 0, 255};
    static const uint8_t thirds[] = {85, 85, 85, 255, 85, 85, 85, 255};
    static const uint8_t halves[] = {0, 0, 0, 255, 2, 0, 0, 255, 2, 0, 0, 255, 0, 0, 0, 255};
    static const uint8_t rounded[] = {1, 0, 0, 255, 2, 0, 0, 255, 1, 0, 0, 255};
    static const uint8_t nearest[] = {0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255, 255, 0, 0, 0, 255, 0, 0, 0, 255};
    static const uint8_t transparent[] = {255, 0, 0, 0, 0, 255, 0, 255, 0, 0, 255, 0};
    static const uint8_t green[] = {0, 255, 0, 85, 0, 255, 0, 85};
    static const uint8_t partial[] = {255, 0, 0, 128, 0, 255, 0, 255, 0, 0, 255, 0};
    static const uint8_t partial_expected[] = {128, 127, 0, 170, 0, 255, 0, 85};
    xx_image image;
    CHECK(xx_image_create(&image, 3, 1) == XX_IMAGE_OK);
    if (!image.frame_count) return;
    memcpy(image.frames[0].rgba, symmetric, sizeof(symmetric));
    check_scale(&image, 0, 2, 1, thirds);
    check_scale(&image, 0, 5, 1, nearest);
    memcpy(image.frames[0].rgba, transparent, sizeof(transparent));
    check_scale(&image, 0, 2, 1, green);
    check_scale(&image, 0, 3, 1, transparent); /* preserve hidden RGB at identity */
    memcpy(image.frames[0].rgba, partial, sizeof(partial));
    check_scale(&image, 0, 2, 1, partial_expected);
    for (unsigned i = 0; i < 3; ++i) image.frames[0].rgba[i * 4 + 3] = 0;
    check_scale(&image, 0, 2, 1, NULL);
    image.frames[0].rgba[7] = 1; /* alpha rounds to zero: RGB is canonical zero */
    check_scale(&image, 0, 2, 1, NULL);
    xx_image_free(&image);
    CHECK(xx_image_create(&image, 1, 3) == XX_IMAGE_OK);
    if (!image.frame_count) return;
    memcpy(image.frames[0].rgba, symmetric, sizeof(symmetric));
    check_scale(&image, 0, 1, 2, thirds);
    xx_image_free(&image);
    for (unsigned transpose = 0; transpose < 2; ++transpose) {
        CHECK(xx_image_create(&image, transpose ? 1 : 4, transpose ? 4 : 1) == XX_IMAGE_OK);
        if (!image.frame_count) return;
        memcpy(image.frames[0].rgba, halves, sizeof(halves));
        check_scale(&image, 0, transpose ? 1 : 3, transpose ? 3 : 1, rounded);
        xx_image_free(&image);
    }
}

static uint32_t random_state = 76;
static uint8_t random_byte(void)
{
    random_state = random_state * UINT32_C(1664525) + UINT32_C(1013904223);
    return (uint8_t)(random_state >> 24);
}

static void check_sizes(void)
{
    for (uint32_t sw = 1; sw <= 5; ++sw) for (uint32_t sh = 1; sh <= 5; ++sh) {
        xx_image image;
        CHECK(xx_image_create(&image, sw, sh) == XX_IMAGE_OK);
        if (!image.frame_count) return;
        for (unsigned fixture = 0; fixture < 3; ++fixture) {
            for (uint32_t y = 0; y < sh; ++y) for (uint32_t x = 0; x < sw; ++x) {
                uint8_t *p = image.frames[0].rgba + ((size_t)y * sw + x) * 4;
                uint32_t mx = x < sw - 1 - x ? x : sw - 1 - x, my = y < sh - 1 - y ? y : sh - 1 - y;
                for (unsigned c = 0; c < 3; ++c) p[c] = fixture ? random_byte() : (uint8_t)(2 * (mx + my * sw) + 5 * c);
                p[3] = fixture == 2 ? random_byte() : 255;
            }
            for (uint32_t dw = 1; dw <= 6; ++dw) for (uint32_t dh = 1; dh <= 6; ++dh) check_scale(&image, 0, dw, dh, NULL);
        }
        xx_image_free(&image);
    }
}

static void check_animation_and_pages(void)
{
    xx_image image;
    xx_image_frame *frame;
    static const uint8_t patch[] = {255, 0, 0, 0, 0, 255, 0, 255, 0, 0, 255, 0};
    CHECK(xx_image_create(&image, 3, 4) == XX_IMAGE_OK);
    if (!image.frame_count) return;
    memset(image.frames[0].rgba, 100, 3 * 4 * 4);
    frame = xx_image_add_frame(&image, 3, 1);
    CHECK(frame != NULL);
    if (frame) {
        memcpy(frame->rgba, patch, sizeof(patch));
        frame->x = 1;
        frame->y = 2;
        frame->delay_ms = 25;
        frame->dispose = 3;
        for (unsigned animation = 0; animation < 2; ++animation) {
            image.info.is_animated = animation != 0;
            check_scale(&image, 1, 2, 3, NULL);
            check_scale(&image, 0, 2, 3, NULL);
        }
        /* A later unavailable frame must not prevent previewing frame 0. */
        free(frame->rgba);
        frame->rgba = NULL;
        check_scale(&image, 0, 2, 3, NULL);
    }
    xx_image_free(&image);
}

static void check_arguments(void)
{
    xx_image image, missing;
    uint8_t output[32], before[32];
    xx_image_init(&missing);
    memset(output, 0xa5, sizeof(output));
    memcpy(before, output, sizeof(before));
    CHECK(xx_image_create(&image, 1, 1) == XX_IMAGE_OK);
    if (!image.frame_count) return;
    CHECK(!xxvis_scale_frame(NULL, 0, output, 1, 1));
    CHECK(!xxvis_scale_frame(&missing, 0, output, 1, 1));
    CHECK(!xxvis_scale_frame(&image, 1, output, 1, 1));
    CHECK(!xxvis_scale_frame(&image, 0, NULL, 1, 1));
    CHECK(!xxvis_scale_frame(&image, 0, output, 0, 1));
    CHECK(!xxvis_scale_frame(&image, 0, output, 1, 0));
    CHECK(!xxvis_scale_frame(&image, 0, output, UINT32_MAX, UINT32_MAX));
    missing.frame_count = 1;
    CHECK(!xxvis_scale_frame(&missing, 0, output, 1, 1));
    image.frames[0].width = 0;
    CHECK(!xxvis_scale_frame(&image, 0, output, 1, 1));
    image.frames[0].width = image.frames[0].height = UINT32_MAX;
    CHECK(!xxvis_scale_frame(&image, 0, output, 1, 1));
    image.frames[0].width = image.frames[0].height = 1;
    free(image.frames[0].rgba);
    image.frames[0].rgba = NULL;
    CHECK(!xxvis_scale_frame(&image, 0, output, 1, 1));
    CHECK(!memcmp(output, before, sizeof(output)));
    xx_image_free(&image);
}

int main(int argc, char **argv)
{
    if (argc > 2 || (argc == 2 && strcmp(argv[1], "--pixels"))) { fprintf(stderr, "usage: %s [--pixels]\n", argv[0]); return 2; }
    check_known();
    check_sizes();
    check_animation_and_pages();
    if (argc == 1) check_arguments();
    printf("scale frame: %u cases, %u checks, %u failures\n", cases, checks, failures);
    return failures ? 1 : 0;
}
