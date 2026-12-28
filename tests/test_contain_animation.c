/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
/* Padding belongs to the canvas, outside animation disposal rectangles. */
#include "xxvis/xxvis.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)
#define TEST_RED UINT32_C(0xff0000ff)
#define TEST_GREEN UINT32_C(0x00ff00ff)
#define TEST_BLUE UINT32_C(0x0000ffff)
#define TEST_YELLOW UINT32_C(0xffff00ff)

static void init_animation(xx_image *image, uint32_t width, size_t count)
{
    xx_image_init(image);
    image->width = width;
    image->height = 1;
    image->loop_count = 3;
    image->info.is_animated = true;
    image->frames = (xx_image_frame *)calloc(count, sizeof(*image->frames));
    CHECK(image->frames != NULL);
    image->frame_count = image->frame_capacity = count;
}

static void set_frame(xx_image *image, size_t index, int32_t x, uint32_t color, uint32_t dispose)
{
    xx_image_frame *frame = &image->frames[index];
    frame->width = frame->height = 1;
    frame->x = x;
    frame->blend = 1;
    frame->dispose = dispose;
    frame->delay_ms = 17 + (uint32_t)index * 6;
    frame->rgba = (uint8_t *)malloc(4);
    CHECK(frame->rgba != NULL);
    if (frame->rgba) {
        frame->rgba[0] = (uint8_t)(color >> 24);
        frame->rgba[1] = (uint8_t)(color >> 16);
        frame->rgba[2] = (uint8_t)(color >> 8);
        frame->rgba[3] = (uint8_t)color;
    }
}

static void expect_frame(const xx_image *image, size_t index, const uint32_t *colors, uint32_t width, uint32_t height)
{
    uint32_t w = 0, h = 0;
    uint8_t *pixels = xxvis_frame_pixels(image, index, &w, &h);
    uint8_t *composed = xxvis_compose_frame(image, index);
    CHECK(pixels && composed && w == width && h == height);
    if (pixels && composed && w == width && h == height) {
        CHECK(memcmp(pixels, composed, (size_t)width * height * 4) == 0);
        for (uint32_t x = 0; x < width * height; ++x) {
            uint32_t color = (uint32_t)pixels[x * 4] << 24 | (uint32_t)pixels[x * 4 + 1] << 16 |
                             (uint32_t)pixels[x * 4 + 2] << 8 | pixels[x * 4 + 3];
            if (color != colors[x]) {
                fprintf(stderr, "frame %zu pixel %u: %08x expected %08x\n", index, x, (unsigned)color, (unsigned)colors[x]);
                failures++;
            }
        }
    }
    free(pixels);
    free(composed);
}

static void check_metadata(const xx_image *image, size_t count, uint32_t background)
{
    CHECK(image->frame_count == count && image->loop_count == 3 && image->background == background);
    for (size_t i = 0; i < count; ++i) CHECK(image->frames[i].delay_ms == 17 + (uint32_t)i * 6);
}

static void test_single_pixel(uint32_t dispose, uint32_t padding, uint32_t box_width)
{
    xx_image image;
    uint32_t first[] = {padding, TEST_RED, padding}, second[] = {padding, TEST_GREEN, padding};
    init_animation(&image, 1, 2);
    if (!image.frames) return;
    set_frame(&image, 0, 0, TEST_RED, dispose);
    set_frame(&image, 1, 0, TEST_GREEN, 0);
    if (box_width == 2) { first[0] = TEST_RED; first[1] = padding; second[0] = TEST_GREEN; second[1] = padding; }
    CHECK(xxvis_contain(&image, box_width, 1, padding, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    expect_frame(&image, 0, first, box_width, 1);
    expect_frame(&image, 1, second, box_width, 1);
    check_metadata(&image, 2, 0);
    xx_image_free(&image);
}

static void test_partial_background(bool gif)
{
    xx_image image;
    uint32_t empty = gif ? TEST_YELLOW : 0;
    uint32_t first[] = {TEST_BLUE, TEST_RED, empty, TEST_BLUE}, second[] = {TEST_BLUE, empty, TEST_GREEN, TEST_BLUE};
    init_animation(&image, 2, 2);
    if (!image.frames) return;
    if (gif) { strcpy(image.info.codec, "gif"); image.background = TEST_YELLOW; }
    set_frame(&image, 0, 0, TEST_RED, 2);
    set_frame(&image, 1, 1, TEST_GREEN, 0);
    CHECK(xxvis_contain(&image, 4, 1, TEST_BLUE, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    expect_frame(&image, 0, first, 4, 1);
    expect_frame(&image, 1, second, 4, 1);
    check_metadata(&image, 2, gif ? TEST_YELLOW : 0);
    xx_image_free(&image);
}

static void test_partial_previous(void)
{
    xx_image image;
    const uint32_t first[] = {TEST_BLUE, TEST_RED, 0, TEST_BLUE}, second[] = {TEST_BLUE, TEST_GREEN, 0, TEST_BLUE}, third[] = {TEST_BLUE, TEST_RED, TEST_YELLOW, TEST_BLUE};
    init_animation(&image, 2, 3);
    if (!image.frames) return;
    set_frame(&image, 0, 0, TEST_RED, 0);
    set_frame(&image, 1, 0, TEST_GREEN, 3);
    set_frame(&image, 2, 1, TEST_YELLOW, 0);
    CHECK(xxvis_contain(&image, 4, 1, TEST_BLUE, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    expect_frame(&image, 0, first, 4, 1);
    expect_frame(&image, 1, second, 4, 1);
    expect_frame(&image, 2, third, 4, 1);
    check_metadata(&image, 3, 0);
    xx_image_free(&image);
}

static void test_no_padding(void)
{
    xx_image image;
    const uint32_t green[] = {TEST_GREEN};
    init_animation(&image, 1, 2);
    if (!image.frames) return;
    set_frame(&image, 0, 0, TEST_RED, 2);
    set_frame(&image, 1, 0, TEST_GREEN, 0);
    CHECK(xxvis_contain(&image, 1, 1, TEST_BLUE, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    expect_frame(&image, 1, green, 1, 1);
    CHECK(image.frames[0].dispose == 2);
    xx_image_free(&image);
}

static void test_scaled_partial(void)
{
    const uint32_t first[] = {TEST_BLUE, TEST_RED, TEST_RED, 0, 0, TEST_BLUE, TEST_BLUE, TEST_RED, TEST_RED, 0, 0, TEST_BLUE};
    const uint32_t second[] = {TEST_BLUE, 0, 0, TEST_GREEN, TEST_GREEN, TEST_BLUE, TEST_BLUE, 0, 0, TEST_GREEN, TEST_GREEN, TEST_BLUE};
    for (int method = XXVIS_RESAMPLE_NEAREST; method <= XXVIS_RESAMPLE_BOX; ++method) {
        xx_image image;
        init_animation(&image, 2, 2);
        if (!image.frames) return;
        set_frame(&image, 0, 0, TEST_RED, 2);
        set_frame(&image, 1, 1, TEST_GREEN, 0);
        CHECK(xxvis_contain(&image, 6, 2, TEST_BLUE, (xxvis_resample)method) == XX_IMAGE_OK);
        expect_frame(&image, 0, first, 6, 2);
        expect_frame(&image, 1, second, 6, 2);
        check_metadata(&image, 2, 0);
        xx_image_free(&image);
    }
}

static void test_still_pages(void)
{
    xx_image image;
    uint32_t width = 0, height = 0;
    uint8_t *pixels;
    init_animation(&image, 1, 2);
    if (!image.frames) return;
    image.info.is_animated = false;
    set_frame(&image, 0, 0, TEST_RED, 0);
    set_frame(&image, 1, 0, TEST_GREEN, 0);
    CHECK(xxvis_contain(&image, 3, 1, TEST_BLUE, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    CHECK(!xxvis_is_animation(&image));
    pixels = xxvis_frame_pixels(&image, 1, &width, &height);
    CHECK(pixels && width == 1 && height == 1);
    if (pixels) CHECK(pixels[0] == 0 && pixels[1] == 255 && pixels[2] == 0 && pixels[3] == 255);
    free(pixels);
    xx_image_free(&image);
}

int main(void)
{
    test_single_pixel(2, TEST_BLUE, 3);
    test_single_pixel(3, TEST_BLUE, 3);
    test_single_pixel(2, UINT32_C(0x0000ff80), 3);
    test_single_pixel(2, 0, 3);
    test_single_pixel(2, TEST_BLUE, 2); /* one-sided padding: pad_x == 0 */
    test_partial_background(false);
    test_partial_background(true);
    test_partial_previous();
    test_no_padding();
    test_scaled_partial();
    test_still_pages();
    if (failures) { fprintf(stderr, "test_contain_animation: %d failures\n", failures); return 1; }
    puts("test_contain_animation: ok");
    return 0;
}
