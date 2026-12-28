/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
/* A real PNG is inspected and decoded independently for every edit. */
#include "xxvis/xxvis.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks, failures;
#define CHECK(c) do { ++checks; if (!(c)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)

/* 3 x 2, RGBA8, non-interlaced, filter 0, with independently known pixels. */
static const uint8_t png[] = {
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d,
    0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00, 0x02,
    0x08, 0x06, 0x00, 0x00, 0x00, 0x9d, 0x74, 0x66, 0x1a, 0x00, 0x00, 0x00,
    0x23, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9c, 0x63, 0x10, 0xd1, 0xb0, 0xf9,
    0x1f, 0x90, 0x52, 0xf1, 0xbf, 0x67, 0xc1, 0x96, 0xff, 0x0c, 0x27, 0xe4,
    0xa2, 0xfe, 0x1b, 0x6d, 0x71, 0xfb, 0x9f, 0x77, 0x67, 0xda, 0x7f, 0x00,
    0xa0, 0xd3, 0x0d, 0xcb, 0x4b, 0xf8, 0xcf, 0xff, 0x00, 0x00, 0x00, 0x00,
    0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82
};
static const uint8_t pixels[] = {
    20, 40, 60, 255, 80, 100, 120, 255, 140, 160, 180, 255,
    200, 30, 90, 255, 50, 180, 70, 255, 110, 220, 150, 255
};
static const float identity[] = {1};

/* name, call, resulting width/height, whether decoded pixels should change. */
#define EDITS(X) \
    X(rotate, xxvis_rotate(image, 1), 2, 3, true) \
    X(flip_h, xxvis_flip(image, true), 3, 2, true) \
    X(flip_v, xxvis_flip(image, false), 3, 2, true) \
    X(orientation, xxvis_apply_orientation(image, 6), 2, 3, true) \
    X(crop, xxvis_crop(image, 1, 0, 1, 1), 1, 1, true) \
    X(resize, xxvis_resize(image, 6, 4, XXVIS_RESAMPLE_NEAREST), 6, 4, true) \
    X(contain, xxvis_contain(image, 6, 4, 0, XXVIS_RESAMPLE_NEAREST), 6, 4, true) \
    X(invert, xxvis_invert(image), 3, 2, true) \
    X(brightness, xxvis_brightness_contrast(image, 20, 0), 3, 2, true) \
    X(opacity, xxvis_opacity(image, 50), 3, 2, true) \
    X(hsl, xxvis_hsl(image, 90, 0, 0), 3, 2, true) \
    X(blur, xxvis_blur(image, 1), 3, 2, true) \
    X(sharpen, xxvis_sharpen(image, 1, 100, 0), 3, 2, true) \
    X(normalise, xxvis_normalise(image), 3, 2, true) \
    X(convolve, xxvis_convolve(image, identity, 1, 1, 10), 3, 2, true) \
    X(grayscale, xxvis_apply_filter(image, XXVIS_FILTER_GRAYSCALE), 3, 2, true) \
    X(sepia, xxvis_apply_filter(image, XXVIS_FILTER_SEPIA), 3, 2, true) \
    X(emboss, xxvis_apply_filter(image, XXVIS_FILTER_EMBOSS), 3, 2, true) \
    X(edges, xxvis_apply_filter(image, XXVIS_FILTER_EDGES), 3, 2, true) \
    X(smooth, xxvis_apply_filter(image, XXVIS_FILTER_SMOOTH), 3, 2, true) \
    X(filter_sharpen, xxvis_apply_filter(image, XXVIS_FILTER_SHARPEN), 3, 2, true) \
    X(posterize, xxvis_apply_filter(image, XXVIS_FILTER_POSTERIZE), 3, 2, true) \
    X(solarize, xxvis_apply_filter(image, XXVIS_FILTER_SOLARIZE), 3, 2, true) \
    X(dither_none, xxvis_dither(image, NULL, 2, XXVIS_DITHER_NONE), 3, 2, true) \
    X(dither_fs, xxvis_dither(image, NULL, 2, XXVIS_DITHER_FLOYD_STEINBERG), 3, 2, true) \
    X(dither_atkinson, xxvis_dither(image, NULL, 2, XXVIS_DITHER_ATKINSON), 3, 2, true) \
    X(dither_bayer4, xxvis_dither(image, NULL, 2, XXVIS_DITHER_BAYER4), 3, 2, true) \
    X(dither_bayer8, xxvis_dither(image, NULL, 2, XXVIS_DITHER_BAYER8), 3, 2, true) \
    X(text, xxvis_draw_text(image, -2, 0, "#", 0xffffffff, 1), 3, 2, true) \
    X(rotate_zero, xxvis_rotate(image, 0), 3, 2, false) \
    X(rotate_full, xxvis_rotate(image, -4), 3, 2, false) \
    X(orientation_identity, xxvis_apply_orientation(image, 1), 3, 2, false) \
    X(crop_identity, xxvis_crop(image, 0, 0, 3, 2), 3, 2, false) \
    X(resize_identity, xxvis_resize(image, 3, 2, XXVIS_RESAMPLE_NEAREST), 3, 2, false) \
    X(contain_identity, xxvis_contain(image, 3, 2, 0, XXVIS_RESAMPLE_NEAREST), 3, 2, false) \
    X(cover_identity, xxvis_cover(image, 3, 2, XXVIS_RESAMPLE_NEAREST), 3, 2, false) \
    X(brightness_identity, xxvis_brightness_contrast(image, 0, 0), 3, 2, false) \
    X(opacity_identity, xxvis_opacity(image, 100), 3, 2, false) \
    X(hsl_identity, xxvis_hsl(image, 0, 0, 0), 3, 2, false) \
    X(blur_identity, xxvis_blur(image, 0), 3, 2, false) \
    X(sharpen_zero_sigma, xxvis_sharpen(image, 0, 100, 0), 3, 2, false) \
    X(sharpen_zero_amount, xxvis_sharpen(image, 1, 0, 0), 3, 2, false) \
    X(convolve_identity, xxvis_convolve(image, identity, 1, 1, 0), 3, 2, false) \
    X(text_empty, xxvis_draw_text(image, 0, 0, "", 0xffffffff, 1), 3, 2, false) \
    X(text_transparent, xxvis_draw_text(image, 0, 0, "a", 0xffffff00, 1), 3, 2, false) \
    X(text_clipped, xxvis_draw_text(image, 100, 100, "a", 0xffffffff, 1), 3, 2, false)

#define DEFINE_EDIT(name, call, w, h, changed) static xx_image_status edit_##name(xx_image *image) { return call; }
EDITS(DEFINE_EDIT)
#undef DEFINE_EDIT
static const struct edit {
    const char *name;
    xx_image_status (*apply)(xx_image *image);
    uint32_t width, height;
    bool changed;
} edits[] = {
#define EDIT_ENTRY(name, call, w, h, changed) {#name, edit_##name, w, h, changed},
    EDITS(EDIT_ENTRY)
#undef EDIT_ENTRY
};

static void check_metadata(const char *path, bool memory)
{
    xx_image image, before;
    xx_image_status status = memory ? xx_image_inspect_memory(png, sizeof(png), &image) : xx_image_inspect_file(path, &image);
    CHECK(status == XX_IMAGE_OK);
    if (status != XX_IMAGE_OK) return;
    CHECK(image.width == 3 && image.height == 2);
    CHECK(!strcmp(image.info.codec, "png"));
    CHECK(image.frame_count == 0 && image.frames == NULL);
    CHECK(image.prop_count != 0);
    memcpy(&before, &image, sizeof(before));
    for (size_t i = 0; i < sizeof(edits) / sizeof(edits[0]); ++i) {
        status = edits[i].apply(&image);
        CHECK(status == XX_IMAGE_ERR_ARGUMENT);
        if (status != XX_IMAGE_ERR_ARGUMENT) fprintf(stderr, "inspect_%s %s: got status %d\n", memory ? "memory" : "file", edits[i].name, (int)status);
        CHECK(!memcmp(&image, &before, sizeof(image)));
    }
    xx_image_free(&image);
}

static void check_decoded(const char *path)
{
    xx_image_load_options options;
    xx_image_load_options_init(&options);
    options.keep_source = true;
    for (size_t i = 0; i < sizeof(edits) / sizeof(edits[0]); ++i) {
        const struct edit *edit = &edits[i];
        xx_image image;
        xx_image_status status = xx_image_load_file(path, NULL, &options, &image);
        CHECK(status == XX_IMAGE_OK);
        if (status != XX_IMAGE_OK) continue;
        CHECK(image.frame_count == 1 && image.frames && image.frames[0].rgba);
        if (image.frame_count != 1 || !image.frames || !image.frames[0].rgba) { xx_image_free(&image); continue; }
        CHECK(!memcmp(image.frames[0].rgba, pixels, sizeof(pixels)));
        status = edit->apply(&image);
        CHECK(status == XX_IMAGE_OK);
        if (status != XX_IMAGE_OK) fprintf(stderr, "decoded %s: got status %d\n", edit->name, (int)status);
        CHECK(image.width == edit->width && image.height == edit->height);
        CHECK(image.frame_count == 1 && image.frames[0].width == edit->width && image.frames[0].height == edit->height);
        CHECK(image.source_size == sizeof(png) && image.source && !memcmp(image.source, png, sizeof(png)));
        if (image.width == edit->width && image.height == edit->height) {
            bool changed = edit->width != 3 || edit->height != 2 || memcmp(image.frames[0].rgba, pixels, sizeof(pixels));
            CHECK(changed == edit->changed);
            if (changed != edit->changed) fprintf(stderr, "decoded %s: changed=%d expected=%d\n", edit->name, (int)changed, (int)edit->changed);
            if (!strcmp(edit->name, "rotate") || !strcmp(edit->name, "orientation")) {
                static const unsigned map[] = {3, 0, 4, 1, 5, 2};
                for (size_t p = 0; p < 6; ++p) CHECK(!memcmp(image.frames[0].rgba + p * 4, pixels + map[p] * 4, 4));
            } else if (!strcmp(edit->name, "crop")) {
                CHECK(!memcmp(image.frames[0].rgba, pixels + 4, 4));
            } else if (!strcmp(edit->name, "resize") || !strcmp(edit->name, "contain")) {
                for (size_t y = 0; y < 4; ++y) for (size_t x = 0; x < 6; ++x)
                    CHECK(!memcmp(image.frames[0].rgba + (y * 6 + x) * 4, pixels + (y / 2 * 3 + x / 2) * 4, 4));
            } else if (!strcmp(edit->name, "opacity")) {
                for (size_t p = 0; p < 6; ++p) CHECK(image.frames[0].rgba[p * 4 + 3] == 128);
            } else if (!strcmp(edit->name, "invert")) {
                for (size_t p = 0; p < 24; ++p) CHECK(image.frames[0].rgba[p] == (p % 4 == 3 ? pixels[p] : 255 - pixels[p]));
            } else if (!strcmp(edit->name, "text")) {
                CHECK(!memcmp(image.frames[0].rgba, "\xff\xff\xff\xff", 4));
            }
        }
        xx_image_free(&image);
    }
}

int main(int argc, char **argv)
{
    FILE *file;
    if (argc != 2) { fprintf(stderr, "usage: %s new-fixture.png\n", argv[0]); return 2; }
    file = fopen(argv[1], "wbx");
    CHECK(file != NULL);
    if (!file) return 1;
    CHECK(fwrite(png, 1, sizeof(png), file) == sizeof(png));
    CHECK(fclose(file) == 0);
    check_metadata(argv[1], false);
    check_metadata(argv[1], true);
    check_decoded(argv[1]);
    for (size_t i = 0; i < sizeof(edits) / sizeof(edits[0]); ++i) {
        xx_image empty, before;
        xx_image_init(&empty);
        memcpy(&before, &empty, sizeof(before));
        CHECK(edits[i].apply(NULL) == XX_IMAGE_ERR_ARGUMENT);
        CHECK(edits[i].apply(&empty) == XX_IMAGE_ERR_ARGUMENT);
        CHECK(!memcmp(&empty, &before, sizeof(empty)));
        xx_image_free(&empty);
    }
    CHECK(remove(argv[1]) == 0);
    printf("metadata edits: %u checks, %u failures\n", checks, failures);
    return failures ? 1 : 0;
}
