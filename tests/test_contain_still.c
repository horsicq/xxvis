/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
#include "xxvis/xxvis.h"
#include "xxfclib/formats/image/xx_image_codec.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks, failures, pages;
#define CHECK(c) do { ++checks; if (!(c)) { ++failures; fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)
#define STILL_RED UINT32_C(0xff0000ff)
#define STILL_GREEN UINT32_C(0x00ff00ff)
#define STILL_BLUE UINT32_C(0x0000ffff)
#define STILL_YELLOW UINT32_C(0xffff00ff)

static bool add_page(xx_image *image, uint32_t width, uint32_t height, int32_t x, int32_t y, uint32_t color)
{
    xx_image_frame *frame = xx_image_add_frame(image, width, height);
    CHECK(frame != NULL);
    if (!frame) return false;
    frame->x = x;
    frame->y = y;
    frame->dispose = 2;
    frame->blend = 0;
    frame->delay_ms = 31 + (uint32_t)image->frame_count;
    for (size_t p = 0; p < (size_t)width * height; ++p) {
        frame->rgba[p * 4] = (uint8_t)(color >> 24);
        frame->rgba[p * 4 + 1] = (uint8_t)(color >> 16);
        frame->rgba[p * 4 + 2] = (uint8_t)(color >> 8);
        frame->rgba[p * 4 + 3] = (uint8_t)color;
    }
    return true;
}

static void init_pages(xx_image *image, uint32_t width, uint32_t height)
{
    xx_image_init(image);
    image->width = width;
    image->height = height;
    image->background = STILL_YELLOW;
    image->loop_count = 7;
    strcpy(image->info.codec, "tiff");
    image->info.has_alpha = true;
    image->info.is_animated = false;
}

static void expect_page(const xx_image *image, size_t index, uint32_t width, uint32_t height, const uint32_t *expected)
{
    uint32_t w = 0, h = 0;
    uint8_t *pixels = xxvis_frame_pixels(image, index, &w, &h);
    uint8_t *composed = xxvis_compose_frame(image, index);
    const xx_image_frame *frame = &image->frames[index];
    ++pages;
    CHECK(!xxvis_is_animation(image));
    CHECK(frame->width == width && frame->height == height && frame->x == 0 && frame->y == 0);
    CHECK(frame->dispose == 2 && frame->blend == 0 && frame->delay_ms == 32 + (uint32_t)index);
    CHECK(pixels && composed && w == width && h == height);
    if (pixels && composed && w == width && h == height) {
        CHECK(!memcmp(pixels, composed, (size_t)width * height * 4));
        for (size_t p = 0; p < (size_t)width * height; ++p) {
            uint32_t color = (uint32_t)pixels[p * 4] << 24 | (uint32_t)pixels[p * 4 + 1] << 16 |
                             (uint32_t)pixels[p * 4 + 2] << 8 | pixels[p * 4 + 3];
            CHECK(color == expected[p]);
            if (color != expected[p]) fprintf(stderr, "page %zu pixel %zu: %08x expected %08x\n", index, p, color, expected[p]);
        }
    }
    free(pixels);
    free(composed);
}

static void test_padding(xxvis_resample method, uint32_t background, uint32_t width, uint32_t height)
{
    xx_image image;
    xx_image_info info;
    const uint32_t colors[] = {STILL_RED, STILL_GREEN, UINT32_C(0xff000080)};
    uint32_t expected[16];
    uint32_t fit = width < height ? width : height;
    init_pages(&image, 1, 1);
    for (size_t i = 0; i < 3; ++i) if (!add_page(&image, 1, 1, 0, 0, colors[i])) goto done;
    memcpy(&info, &image.info, sizeof(info));
    CHECK(xxvis_contain(&image, width, height, background, method) == XX_IMAGE_OK);
    CHECK(image.width == width && image.height == height && image.frame_count == 3);
    CHECK(!memcmp(&info, &image.info, sizeof(info)) && image.background == STILL_YELLOW && image.loop_count == 7);
    for (size_t i = 0; i < 3; ++i) {
        for (size_t p = 0; p < (size_t)width * height; ++p) expected[p] = background;
        for (uint32_t y = 0; y < fit; ++y)
            for (uint32_t x = 0; x < fit; ++x)
                expected[((height - fit) / 2 + y) * width + (width - fit) / 2 + x] = colors[i];
        expect_page(&image, i, width, height, expected);
    }
done:
    xx_image_free(&image);
}

static void test_rectangles(xxvis_resample method)
{
    xx_image image;
    const uint32_t expected[][8] = {
        {STILL_BLUE, STILL_RED, STILL_RED, STILL_BLUE, STILL_BLUE, STILL_RED, STILL_RED, STILL_BLUE},
        {STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_GREEN, STILL_BLUE},
        {STILL_YELLOW, STILL_YELLOW, STILL_YELLOW, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE},
        {STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE, STILL_BLUE},
        {STILL_BLUE, STILL_RED, STILL_RED, STILL_RED, STILL_BLUE, STILL_RED, STILL_RED, STILL_RED}
    };
    init_pages(&image, 2, 2);
    if (!add_page(&image, 2, 2, 0, 0, STILL_RED) || !add_page(&image, 1, 1, 1, 1, STILL_GREEN) ||
        !add_page(&image, 3, 1, -1, 0, STILL_YELLOW) || !add_page(&image, 1, 1, 20, -20, STILL_GREEN) ||
        !add_page(&image, 4, 2, 0, 0, STILL_RED)) goto done;
    CHECK(xxvis_contain(&image, 4, 2, STILL_BLUE, method) == XX_IMAGE_OK);
    for (size_t i = 0; i < 5; ++i) expect_page(&image, i, 4, 2, expected[i]);
done:
    xx_image_free(&image);
}

static void test_mixed_no_padding(xxvis_resample method)
{
    xx_image image;
    const uint32_t first[] = {STILL_RED, STILL_RED}, second[] = {STILL_BLUE, STILL_GREEN};
    init_pages(&image, 2, 1);
    if (!add_page(&image, 2, 1, 0, 0, STILL_RED) || !add_page(&image, 1, 1, 1, 0, STILL_GREEN)) goto done;
    CHECK(xxvis_contain(&image, 2, 1, STILL_BLUE, method) == XX_IMAGE_OK);
    expect_page(&image, 0, 2, 1, first);
    expect_page(&image, 1, 2, 1, second);
done:
    xx_image_free(&image);
}

int main(void)
{
    const uint32_t backgrounds[] = {STILL_BLUE, UINT32_C(0x0000ff80), 0};
    for (int method = XXVIS_RESAMPLE_NEAREST; method <= XXVIS_RESAMPLE_BOX; ++method) {
        for (size_t bg = 0; bg < 3; ++bg) {
            test_padding((xxvis_resample)method, backgrounds[bg], 3, 1);
            test_padding((xxvis_resample)method, backgrounds[bg], 4, 1);
            test_padding((xxvis_resample)method, backgrounds[bg], 1, 4);
            test_padding((xxvis_resample)method, backgrounds[bg], 6, 2);
        }
        test_rectangles((xxvis_resample)method);
        test_mixed_no_padding((xxvis_resample)method);
    }
    printf("contain_still: %u pages, %u checks, %u failures\n", pages, checks, failures);
    return failures ? 1 : 0;
}
