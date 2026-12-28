/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
#include "xxvis/xxvis.h"
#include "xxfclib/formats/image/xx_image_codec.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned failures, checks, compared_frames;
#define CHECK(c) do { ++checks; if (!(c)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)
static const uint32_t red[] = {0xff0000ffu}, green[] = {0x00ff00ffu}, blue[] = {0x0000ffffu};
static const uint32_t transparent[] = {0x12345600u};
static const uint32_t pair[] = {0x00ff00ffu, 0x0000ffffu};
static const uint32_t alpha_pair[] = {0x12345600u, 0xff0000ffu};
static const uint32_t reverse_alpha_pair[] = {0x0000ffffu, 0x12345600u};
static const uint32_t pattern[] = {0xff0000ffu, 0x00ff0080u, 0x0000ffffu, 0x12345600u, 0xff00ff40u, 0x00ffffffu};

static bool init_image(xx_image *image, uint32_t width, uint32_t height, bool gif, bool alpha)
{
    xx_image_init(image);
    image->width = width;
    image->height = height;
    image->background = 0xffff00ffu;
    image->loop_count = 7;
    strcpy(image->info.codec, gif ? "gif" : "apng");
    image->info.has_alpha = alpha;
    image->info.is_animated = true;
    image->info.bits_per_pixel = 8;
    image->info.dpi_x = 72;
    image->info.dpi_y = 96;
    image->palette[0] = red[0];
    image->palette[1] = blue[0];
    image->palette_count = 2;
    image->source = (uint8_t *)malloc(4);
    CHECK(image->source != NULL);
    if (!image->source) return false;
    memcpy(image->source, "src!", 4);
    image->source_size = 4;
    CHECK(xx_image_add_prop_text(image, "test", "name", "nearest animation") == XX_IMAGE_OK);
    return true;
}

static void add_patch(xx_image *image, int32_t x, int32_t y, uint32_t width, uint32_t height,
                      const uint32_t *colors, size_t color_count, uint32_t dispose, uint32_t blend)
{
    xx_image_frame *frame = xx_image_add_frame(image, width, height);
    CHECK(frame != NULL);
    if (!frame) return;
    frame->x = x;
    frame->y = y;
    frame->dispose = dispose;
    frame->blend = blend;
    frame->delay_ms = 19 + (uint32_t)image->frame_count * 7;
    for (size_t p = 0; p < (size_t)width * height; ++p) {
        uint32_t color = colors[p % color_count];
        frame->rgba[p * 4] = (uint8_t)(color >> 24);
        frame->rgba[p * 4 + 1] = (uint8_t)(color >> 16);
        frame->rgba[p * 4 + 2] = (uint8_t)(color >> 8);
        frame->rgba[p * 4 + 3] = (uint8_t)color;
    }
}
#define PATCH(img,x,y,w,h,c,d,b) add_patch(img,x,y,w,h,c,sizeof(c)/sizeof(c[0]),d,b)

enum operation { RESIZE, CONTAIN, COVER };

static xx_image_status transform(xx_image *image, uint32_t width, uint32_t height, enum operation operation)
{
    if (operation == CONTAIN) return xxvis_contain(image, width, height, 0x765432ffu, XXVIS_RESAMPLE_NEAREST);
    if (operation == COVER) return xxvis_cover(image, width, height, XXVIS_RESAMPLE_NEAREST);
    return xxvis_resize(image, width, height, XXVIS_RESAMPLE_NEAREST);
}

/* flags: 0 preserves patch controls; 1 requires baked replacements; 2 allows
 * the documented GIF-background fallback, while still checking every pixel. */
static void compare_frames(const char *label, const xx_image *source, uint32_t width, uint32_t height, enum operation operation, int flags)
{
    xx_image actual;
    xx_image_info info;
    xx_image_frame *frames;
    xx_image_property *props;
    uint8_t *source_bytes;
    size_t capacity;
    CHECK(xx_image_copy(&actual, source) == XX_IMAGE_OK);
    if (!actual.frames) return;
    memcpy(&info, &actual.info, sizeof(info));
    frames = actual.frames;
    props = actual.props;
    source_bytes = actual.source;
    capacity = actual.frame_capacity;
    CHECK(transform(&actual, width, height, operation) == XX_IMAGE_OK);
    CHECK(actual.frames == frames && actual.frame_capacity == capacity);
    CHECK(actual.frame_count == source->frame_count && actual.loop_count == source->loop_count);
    CHECK(actual.background == source->background && actual.palette_count == source->palette_count);
    CHECK(memcmp(actual.palette, source->palette, sizeof(actual.palette)) == 0);
    CHECK(memcmp(&actual.info, &info, sizeof(info)) == 0);
    CHECK(actual.props == props && actual.prop_count == 1 && strcmp(props[0].text, "nearest animation") == 0);
    CHECK(actual.source == source_bytes && actual.source_size == 4 && memcmp(source_bytes, "src!", 4) == 0);
    for (size_t i = 0; i < source->frame_count; ++i) {
        xx_image reference;
        uint8_t *before = xxvis_compose_frame(source, i), *expected, *pixels, *via_frame;
        uint32_t fw = 0, fh = 0;
        const xx_image_frame *frame = &actual.frames[i];
        CHECK(before != NULL);
        if (!before) continue;
        xx_image_init(&reference);
        CHECK(xx_image_create(&reference, source->width, source->height) == XX_IMAGE_OK);
        if (!reference.frames) { free(before); continue; }
        free(reference.frames[0].rgba);
        reference.frames[0].rgba = before;
        CHECK(transform(&reference, width, height, operation) == XX_IMAGE_OK);
        CHECK(actual.width == reference.width && actual.height == reference.height);
        expected = xxvis_compose_frame(&reference, 0);
        pixels = xxvis_compose_frame(&actual, i);
        via_frame = xxvis_frame_pixels(&actual, i, &fw, &fh);
        CHECK(expected && pixels && via_frame && fw == actual.width && fh == actual.height);
        if (expected && pixels && via_frame && actual.width == reference.width && actual.height == reference.height) {
            size_t bytes = (size_t)actual.width * actual.height * 4;
            if (memcmp(expected, pixels, bytes) != 0) {
                fprintf(stderr, "%s frame %zu: compose(resize) != resize(compose)\n", label, i);
                failures++;
            }
            CHECK(memcmp(pixels, via_frame, bytes) == 0);
            ++compared_frames;
        }
        CHECK(frame->delay_ms == source->frames[i].delay_ms);
        CHECK(frame->width && frame->height && frame->rgba);
        CHECK(frame->x >= 0 && frame->y >= 0);
        CHECK((frame->x == (int32_t)actual.width && !frame->y && frame->width == 1 && frame->height == 1) ||
              ((uint64_t)frame->x + frame->width <= actual.width && (uint64_t)frame->y + frame->height <= actual.height));
        if (flags == 1 || (flags == 2 && (frame->dispose != source->frames[i].dispose || frame->blend != source->frames[i].blend))) {
            CHECK(frame->dispose == 0 && frame->blend == 1);
            CHECK(!frame->x && !frame->y && frame->width == actual.width && frame->height == actual.height);
        } else if (!flags) {
            CHECK(frame->dispose == source->frames[i].dispose && frame->blend == source->frames[i].blend);
        }
        free(expected);
        free(pixels);
        free(via_frame);
        xx_image_free(&reference);
    }
    xx_image_free(&actual);
}

static void expect_final(const xx_image *source, uint32_t width, uint32_t height, const uint32_t *expected)
{
    xx_image image;
    uint8_t *pixels;
    CHECK(xx_image_copy(&image, source) == XX_IMAGE_OK);
    if (!image.frames) return;
    CHECK(xxvis_resize(&image, width, height, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    pixels = xxvis_compose_frame(&image, image.frame_count - 1);
    CHECK(pixels != NULL);
    if (pixels) for (size_t p = 0; p < (size_t)width * height; ++p) {
        uint32_t color = (uint32_t)pixels[p * 4] << 24 | (uint32_t)pixels[p * 4 + 1] << 16 |
                         (uint32_t)pixels[p * 4 + 2] << 8 | pixels[p * 4 + 3];
        CHECK(color == expected[p]);
    }
    free(pixels);
    xx_image_free(&image);
}

static void test_axes(void)
{
    static const uint32_t enlarged[] = {0xff0000ffu, 0x00ff00ffu, 0x00ff00ffu, 0x0000ffffu};
    static const uint32_t shrunk[] = {0xff0000ffu, 0x00ff00ffu};
    for (unsigned vertical = 0; vertical < 2; ++vertical) {
        xx_image image;
        if (!init_image(&image, vertical ? 1 : 3, vertical ? 3 : 1, false, false)) return;
        PATCH(&image, 0, 0, 1, 1, red, 0, 1);
        PATCH(&image, vertical ? 0 : 1, vertical ? 1 : 0, 1, 1, green, 0, 1);
        PATCH(&image, vertical ? 0 : 2, vertical ? 2 : 0, 1, 1, blue, 0, 1);
        compare_frames("retained upscale", &image, vertical ? 1 : 4, vertical ? 4 : 1, RESIZE, 0);
        expect_final(&image, vertical ? 1 : 4, vertical ? 4 : 1, enlarged);
        xx_image_free(&image);
        if (!init_image(&image, vertical ? 1 : 4, vertical ? 4 : 1, false, false)) return;
        PATCH(&image, 0, 0, vertical ? 1 : 4, vertical ? 4 : 1, red, 0, 1);
        PATCH(&image, vertical ? 0 : 3, vertical ? 3 : 0, 1, 1, green, 0, 1);
        compare_frames("last pixel downscale", &image, vertical ? 1 : 2, vertical ? 2 : 1, RESIZE, 0);
        expect_final(&image, vertical ? 1 : 2, vertical ? 2 : 1, shrunk);
        xx_image_free(&image);
        if (!init_image(&image, vertical ? 1 : 3, vertical ? 3 : 1, false, false)) return;
        PATCH(&image, 0, 0, vertical ? 1 : 3, vertical ? 3 : 1, red, 0, 1);
        PATCH(&image, vertical ? 0 : 1, vertical ? 1 : 0, vertical ? 1 : 2, vertical ? 2 : 1, pair, 0, 1);
        compare_frames("multicolor global sampling", &image, vertical ? 1 : 4, vertical ? 4 : 1, RESIZE, 0);
        expect_final(&image, vertical ? 1 : 4, vertical ? 4 : 1, enlarged);
        xx_image_free(&image);
    }
}

static void test_disappearing(void)
{
    for (unsigned gif = 0; gif < 2; ++gif) for (unsigned vertical = 0; vertical < 2; ++vertical)
    for (unsigned dispose = 0; dispose <= 3; ++dispose) for (unsigned blend = 0; blend < 2; ++blend) {
        xx_image image;
        if (dispose == 1) continue;
        if (!init_image(&image, vertical ? 1 : 4, vertical ? 4 : 1, gif != 0, false)) return;
        PATCH(&image, vertical ? 0 : 1, vertical ? 1 : 0, 1, 1, red, 0, 1);
        PATCH(&image, 0, 0, 1, 1, green, dispose, blend);
        PATCH(&image, vertical ? 0 : 3, vertical ? 3 : 0, 1, 1, blue, 0, 1);
        compare_frames("disappearing update", &image, vertical ? 1 : 2, vertical ? 2 : 1, RESIZE, 0);
        xx_image_free(&image);
    }
}

static void test_rectangles(void)
{
    for (unsigned gif = 0; gif < 2; ++gif) for (unsigned dispose = 0; dispose <= 3; ++dispose)
    for (unsigned blend = 0; blend < 2; ++blend) {
        xx_image image;
        if (dispose == 1) continue;
        if (!init_image(&image, 5, 4, gif != 0, false)) return;
        PATCH(&image, 0, 0, 5, 4, red, 0, 1);
        PATCH(&image, 1, 1, 3, 2, pattern, dispose, blend);
        PATCH(&image, -1, 2, 3, 3, pattern, 3, 0);
        PATCH(&image, INT32_MAX, INT32_MIN, 1, 1, blue, 2, 1);
        compare_frames("rectangle upscale", &image, 8, 7, RESIZE, gif ? 2 : 0);
        compare_frames("rectangle downscale", &image, 3, 2, RESIZE, gif ? 2 : 0);
        compare_frames("mixed axes", &image, 2, 7, RESIZE, gif ? 2 : 0);
        compare_frames("contain", &image, 9, 9, CONTAIN, 1);
        compare_frames("cover", &image, 3, 3, COVER, gif ? 2 : 0);
        xx_image_free(&image);
    }
}

static void test_gif_transparency(void)
{
    for (unsigned alpha = 0; alpha < 2; ++alpha) for (unsigned dispose = 0; dispose <= 3; ++dispose) {
        xx_image image;
        if (dispose == 1) continue;
        if (!init_image(&image, 4, 1, true, alpha != 0)) return;
        PATCH(&image, 1, 0, 1, 1, red, 0, 1);
        PATCH(&image, 0, 0, 1, 1, transparent, dispose, 1);
        PATCH(&image, 3, 0, 1, 1, blue, 0, 1);
        compare_frames("only alpha frame disappears", &image, 2, 1, RESIZE, 0);
        xx_image_free(&image);
        if (!init_image(&image, 4, 1, true, alpha != 0)) return;
        PATCH(&image, 0, 0, 2, 1, alpha_pair, dispose, 1);
        PATCH(&image, 2, 0, 2, 1, alpha_pair, 0, 1);
        compare_frames("sampling drops last alpha", &image, 2, 1, RESIZE, alpha ? 0 : 1);
        xx_image_free(&image);
        if (!init_image(&image, 4, 2, true, alpha != 0)) return;
        PATCH(&image, 0, 0, 2, 1, alpha_pair, dispose, 1);
        PATCH(&image, 2, 0, 2, 1, reverse_alpha_pair, 0, 1);
        compare_frames("cover drops last alpha", &image, 2, 2, COVER, alpha ? 0 : 1);
        xx_image_free(&image);
    }
}

static void test_limits_and_stills(void)
{
    xx_image image;
    uint8_t *pixels, *old_pixels;
    if (!init_image(&image, UINT32_MAX, UINT32_MAX, false, false)) return;
    PATCH(&image, INT32_MAX, INT32_MAX, 1, 1, blue, 0, 1);
    CHECK(xxvis_resize(&image, 1, 1, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    CHECK(image.frames[0].width == 1 && image.frames[0].height == 1 && !image.frames[0].x && !image.frames[0].y);
    CHECK(memcmp(image.frames[0].rgba, "\0\0\xff\xff", 4) == 0);
    xx_image_free(&image);
    if (!init_image(&image, UINT32_MAX, 1, false, false)) return;
    PATCH(&image, INT32_MAX, 0, 1, 1, blue, 0, 1);
    CHECK(xxvis_resize(&image, 65535, 1, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    CHECK(image.frames[0].x == 32767 && !image.frames[0].y && image.frames[0].width == 1 && image.frames[0].height == 1);
    pixels = xxvis_compose_frame(&image, 0);
    CHECK(pixels != NULL);
    if (pixels) {
        CHECK(memcmp(pixels + 32767 * 4, "\0\0\xff\xff", 4) == 0);
        CHECK(pixels[32766 * 4 + 3] == 0 && pixels[32768 * 4 + 3] == 0);
        free(pixels);
    }
    old_pixels = image.frames[0].rgba;
    CHECK(xxvis_resize(&image, 65536, 1, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_ERR_ARGUMENT);
    CHECK(xxvis_resize(&image, 0, 0, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_ERR_ARGUMENT);
    CHECK(image.width == 65535 && image.height == 1 && image.frames[0].rgba == old_pixels);
    xx_image_free(&image);
    if (!init_image(&image, 3, 1, false, false)) return;
    PATCH(&image, 0, 0, 3, 1, red, 0, 1);
    PATCH(&image, 2, 0, 1, 1, blue, 3, 0);
    image.info.is_animated = false;
    CHECK(!xxvis_is_animation(&image));
    CHECK(xxvis_resize(&image, 4, 1, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    CHECK(image.frames[0].width == 4 && image.frames[1].width == 1 && image.frames[1].x == 3);
    CHECK(image.frames[1].dispose == 3 && image.frames[1].blend == 0);
    xx_image_free(&image);
}

int main(void)
{
    test_axes();
    test_disappearing();
    test_rectangles();
    test_gif_transparency();
    test_limits_and_stills();
    printf("test_resize_animation_nearest: %u checks, %u compared frames, %u failures\n", checks, compared_frames, failures);
    return failures ? 1 : 0;
}
