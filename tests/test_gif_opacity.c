/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
/* Small decoded-frame fixtures keep opacity tests independent of codecs. */
#include "xxvis/xxvis.h"
#include "xxfclib/formats/image/xx_image_codec.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned failures, checks;
#define CHECK(c) do { ++checks; if (!(c)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)
#define TEST_RED UINT32_C(0xff0000ff)
#define TEST_GREEN UINT32_C(0x00ff00ff)
#define TEST_BLUE UINT32_C(0x0000ffff)
#define TEST_RED_HALF UINT32_C(0xff000080)
#define TEST_GREEN_HALF UINT32_C(0x00ff0080)
#define TEST_OVER_HALF UINT32_C(0x55aa00c0)

static bool init_image(xx_image *image, const char *codec, bool alpha, uint32_t width,
                       uint32_t dispose, int32_t second_x, uint32_t blend)
{
    xx_image_init(image);
    image->width = width;
    image->height = 1;
    image->background = TEST_BLUE;
    image->loop_count = 7;
    strcpy(image->info.codec, codec);
    image->info.has_alpha = alpha;
    image->info.is_animated = true;
    image->info.bits_per_pixel = 8;
    image->info.channels = 4;
    for (unsigned i = 0; i < 2; ++i) {
        xx_image_frame *frame = xx_image_add_frame(image, 1, 1);
        CHECK(frame != NULL);
        if (!frame) { xx_image_free(image); return false; }
        frame->x = i ? second_x : 0;
        frame->dispose = i ? 0 : dispose;
        frame->blend = blend;
        frame->delay_ms = 25 + i;
        frame->rgba[0] = i ? 0 : 255;
        frame->rgba[1] = i ? 255 : 0;
        frame->rgba[2] = 0;
        frame->rgba[3] = 255;
    }
    return true;
}

static void expect_frame(const xx_image *image, size_t index, const uint32_t *expected)
{
    uint32_t width = 0, height = 0;
    uint8_t *pixels = xxvis_frame_pixels(image, index, &width, &height);
    uint8_t *composed = xxvis_compose_frame(image, index);
    CHECK(pixels && composed && width == image->width && height == 1);
    if (pixels && composed && width == image->width && height == 1) {
        CHECK(memcmp(pixels, composed, (size_t)width * 4) == 0);
        for (uint32_t x = 0; x < width; ++x) {
            uint32_t color = (uint32_t)pixels[x * 4] << 24 | (uint32_t)pixels[x * 4 + 1] << 16 |
                             (uint32_t)pixels[x * 4 + 2] << 8 | pixels[x * 4 + 3];
            /* RGB under zero alpha has no displayed colour. */
            if (!(expected[x] & 255)) color &= 255;
            CHECK(color == expected[x]);
            if (color != expected[x]) fprintf(stderr, "%s alpha-flag=%d raw-alpha=%u dispose=%u blend=%u frame=%zu x=%u: %08x expected %08x\n",
                image->info.codec, (int)image->info.has_alpha, image->frames[0].rgba[3], image->frames[0].dispose,
                image->frames[index].blend, index, x, (unsigned)color, (unsigned)expected[x]);
        }
    }
    free(pixels);
    free(composed);
}

static void test_opacity(const char *codec, bool source_alpha, int percent, uint32_t dispose, bool partial, uint32_t blend)
{
    xx_image image;
    xx_image_info source_info;
    uint32_t first[2], second[2];
    uint32_t background = strcmp(codec, "gif") == 0 && !source_alpha && percent == 100 ? TEST_BLUE : 0;
    uint32_t red = percent == 100 ? TEST_RED : percent == 50 ? TEST_RED_HALF : 0;
    uint32_t green = percent == 100 ? TEST_GREEN : percent == 50 ? TEST_GREEN_HALF : 0;
    if (!init_image(&image, codec, source_alpha, partial ? 2 : 1, dispose, partial ? 1 : 0, blend)) return;
    memcpy(&source_info, &image.info, sizeof(source_info));
    CHECK(xxvis_opacity(&image, percent) == XX_IMAGE_OK);
    CHECK(image.frames[0].rgba[3] == (percent == 100 ? 255 : percent == 50 ? 128 : 0));
    CHECK(image.frames[1].rgba[3] == image.frames[0].rgba[3]);
    CHECK(memcmp(&image.info, &source_info, sizeof(source_info)) == 0);
    CHECK(image.background == TEST_BLUE && image.loop_count == 7);
    CHECK(image.frames[0].dispose == dispose && image.frames[1].dispose == 0);
    CHECK(image.frames[0].blend == blend && image.frames[1].blend == blend);
    CHECK(image.frames[0].delay_ms == 25 && image.frames[1].delay_ms == 26);
    first[0] = red; first[1] = background;
    if (partial) { second[0] = dispose ? background : red; second[1] = green; }
    else second[0] = percent == 50 && !dispose && !blend ? TEST_OVER_HALF : green;
    expect_frame(&image, 0, first);
    expect_frame(&image, 1, second);
    /* A repeated edit and a 100% call preserve fully transparent playback. */
    if (!percent) {
        CHECK(xxvis_opacity(&image, 0) == XX_IMAGE_OK && xxvis_opacity(&image, 100) == XX_IMAGE_OK);
        expect_frame(&image, 1, second);
    }
    xx_image_free(&image);
}

static void test_unmodified_gif(void)
{
    for (unsigned dispose = 0; dispose <= 3; ++dispose) {
        xx_image image;
        uint32_t first[] = {TEST_RED, TEST_BLUE}, second[] = {dispose == 2 || dispose == 3 ? TEST_BLUE : TEST_RED, TEST_GREEN};
        if (dispose == 1) continue;
        if (!init_image(&image, "gif", false, 2, dispose, 1, 0)) return;
        expect_frame(&image, 0, first);
        expect_frame(&image, 1, second);
        CHECK(!image.info.has_alpha && image.background == TEST_BLUE);
        xx_image_free(&image);
    }
}

static void test_invalid_and_empty(void)
{
    xx_image image;
    if (!init_image(&image, "gif", false, 1, 0, 0, 0)) return;
    CHECK(xxvis_opacity(&image, -1) == XX_IMAGE_ERR_ARGUMENT);
    CHECK(xxvis_opacity(&image, 101) == XX_IMAGE_ERR_ARGUMENT);
    CHECK(image.frames[0].rgba[3] == 255 && !image.info.has_alpha);
    xx_image_free(&image);
    xx_image_init(&image);
    CHECK(xxvis_opacity(&image, 0) == XX_IMAGE_ERR_ARGUMENT && !image.info.has_alpha);
    CHECK(xxvis_opacity(NULL, 0) == XX_IMAGE_ERR_ARGUMENT);
    xx_image_free(&image);
}

static void test_future_frame_availability(void)
{
    static const uint32_t first[] = {TEST_RED, TEST_BLUE};
    static const uint32_t transparent_background[] = {TEST_RED, 0};
    static const uint32_t second[] = {TEST_RED, TEST_GREEN_HALF};
    for (unsigned kind = 0; kind < 4; ++kind) {
        xx_image image;
        uint8_t *saved;
        if (!init_image(&image, "gif", false, 2, 0, 1, 0)) return;
        saved = image.frames[1].rgba;
        if (kind == 0) image.frames[1].rgba = NULL;
        else if (kind == 1) image.frames[1].width = 0;
        else if (kind == 2) image.frames[1].height = 0;
        else image.frames[1].width = image.frames[1].height = UINT32_MAX;
        /* An unavailable future frame must not prevent displaying the first. */
        expect_frame(&image, 0, first);
        image.frames[1].rgba = saved;
        image.frames[1].width = image.frames[1].height = 1;
        xx_image_free(&image);
    }
    {
        xx_image image;
        if (!init_image(&image, "gif", false, 2, 0, 1, 0)) return;
        image.frames[1].rgba[3] = 128;
        /* Available frames share one background choice, including frame zero. */
        expect_frame(&image, 0, transparent_background);
        expect_frame(&image, 1, second);
        CHECK(!image.info.has_alpha && image.background == TEST_BLUE);
        xx_image_free(&image);
    }
}

int main(void)
{
    static const char *const codecs[] = {"gif", "png", "webp"};
    static const uint32_t disposals[] = {0, 2, 3};
    static const int opacity[] = {0, 50, 100};
    for (size_t c = 0; c < sizeof(codecs) / sizeof(codecs[0]); ++c)
        for (unsigned alpha = 0; alpha < 2; ++alpha)
            for (size_t d = 0; d < sizeof(disposals) / sizeof(disposals[0]); ++d)
                for (size_t o = 0; o < sizeof(opacity) / sizeof(opacity[0]); ++o)
                    for (unsigned partial = 0; partial < 2; ++partial)
                        for (unsigned blend = 0; blend < 2; ++blend)
                            test_opacity(codecs[c], alpha != 0, opacity[o], disposals[d], partial != 0, blend);
    test_unmodified_gif();
    test_invalid_and_empty();
    test_future_frame_availability();
    printf("GIF opacity regression: %u checks, %u failures\n", checks, failures);
    return failures ? 1 : 0;
}
