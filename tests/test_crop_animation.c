/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
#include "xxvis/xxvis.h"
#include "xxfclib/formats/image/xx_image_codec.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks, failures, compared;
#define CHECK(c) do { ++checks; if (!(c)) { if (failures < 12) fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)
static const uint32_t red = 0xff0000ffu, green = 0x00ff00ffu, blue = 0x0000ffffu;

static void patch(xx_image *image, int32_t x, int32_t y, uint32_t w, uint32_t h, uint32_t color, unsigned dispose, unsigned blend)
{
    xx_image_frame *f = xx_image_add_frame(image, w, h);
    CHECK(f != NULL);
    if (!f) return;
    f->x = x; f->y = y; f->dispose = dispose; f->blend = blend;
    f->delay_ms = 11 + (uint32_t)image->frame_count * 7;
    for (size_t p = 0; p < (size_t)w * h; ++p) {
        f->rgba[p * 4] = (uint8_t)(color >> 24); f->rgba[p * 4 + 1] = (uint8_t)(color >> 16);
        f->rgba[p * 4 + 2] = (uint8_t)(color >> 8); f->rgba[p * 4 + 3] = (uint8_t)color;
    }
}

static bool fixture(xx_image *image, unsigned codec, bool vertical, unsigned dispose, unsigned blend, bool partial)
{
    xx_image_init(image);
    image->width = vertical ? 3 : 5; image->height = vertical ? 5 : 3;
    image->background = 0x765432ffu; image->loop_count = 9;
    strcpy(image->info.codec, codec ? "gif" : "apng");
    image->info.has_alpha = codec == 2; image->info.is_animated = true;
    image->info.dpi_x = 72; image->info.dpi_y = 96;
    image->source = (uint8_t *)malloc(4);
    if (!image->source) return false;
    memcpy(image->source, "src!", 4); image->source_size = 4;
    CHECK(xx_image_add_prop_text(image, "test", "name", "crop animation") == XX_IMAGE_OK);
    patch(image, 0, 0, partial ? 1 : image->width, partial ? 1 : image->height, red, dispose, 1);
    patch(image, vertical ? 0 : 4, vertical ? 4 : 0, 1, 1, codec == 3 ? 0x12345600u : green, dispose, blend);
    patch(image, vertical ? 1 : 2, vertical ? 2 : 1, 1, 1, codec ? green : 0x00ff0080u, dispose == 2 ? 3 : 2, blend);
    patch(image, vertical ? 1 : 2, vertical ? 2 : 1, 1, 1, blue, 3, 0);
    patch(image, 0, 0, 1, 1, red, 0, 1);
    return image->frame_count == 5;
}

static void compare(const xx_image *source, bool cover, xxvis_resample method, uint32_t width, uint32_t height)
{
    xx_image actual, reference;
    xx_image_info info;
    xx_image_frame *frames;
    xx_image_property *props;
    uint8_t *bytes;
    uint32_t x = 0, y = 0;
    CHECK(xx_image_copy(&actual, source) == XX_IMAGE_OK);
    CHECK(xx_image_copy(&reference, source) == XX_IMAGE_OK);
    if (!actual.frames || !reference.frames) goto done;
    info = actual.info; frames = actual.frames; props = actual.props; bytes = actual.source;
    if (cover) {
        uint32_t rw, rh;
        if ((uint64_t)source->width * height >= (uint64_t)width * source->height) {
            rw = (uint32_t)round((double)source->width * height / source->height); rh = height;
        } else {
            rw = width; rh = (uint32_t)round((double)source->height * width / source->width);
        }
        CHECK(xxvis_resize(&reference, rw, rh, method) == XX_IMAGE_OK);
        x = (rw - width) / 2; y = (rh - height) / 2;
        CHECK(xxvis_cover(&actual, width, height, method) == XX_IMAGE_OK);
    } else {
        x = (source->width - width) / 2; y = (source->height - height) / 2;
        CHECK(xxvis_crop(&actual, x, y, width, height) == XX_IMAGE_OK);
    }
    CHECK(actual.width == width && actual.height == height && actual.frames == frames);
    CHECK(actual.frame_count == source->frame_count && actual.loop_count == source->loop_count);
    CHECK(!memcmp(&actual.info, &info, sizeof(info)) && actual.background == source->background);
    CHECK(actual.props == props && actual.prop_count == 1 && !strcmp(props[0].text, "crop animation"));
    CHECK(actual.source == bytes && actual.source_size == 4 && !memcmp(bytes, "src!", 4));
    for (size_t i = 0; i < actual.frame_count; ++i) {
        uint8_t *full = xxvis_compose_frame(&reference, i), *got;
        uint32_t fw = 0, fh = 0;
        got = xxvis_frame_pixels(&actual, i, &fw, &fh);
        CHECK(full && got && fw == width && fh == height);
        if (full && got) for (uint32_t row = 0; row < height; ++row)
            CHECK(!memcmp(got + (size_t)row * width * 4, full + ((size_t)(y + row) * reference.width + x) * 4, (size_t)width * 4));
        CHECK(actual.frames[i].delay_ms == source->frames[i].delay_ms);
        if (actual.frames[i].blend != reference.frames[i].blend || actual.frames[i].dispose != reference.frames[i].dispose) {
            CHECK(!strcmp(source->info.codec, "gif"));
            CHECK(actual.frames[i].blend == 1 && actual.frames[i].dispose == 0);
            CHECK(actual.frames[i].width == width && actual.frames[i].height == height && !actual.frames[i].x && !actual.frames[i].y);
        }
        free(full); free(got); ++compared;
    }
done:
    xx_image_free(&actual); xx_image_free(&reference);
}

static void last_alpha(bool vertical)
{
    xx_image image;
    if (!fixture(&image, 1, vertical, 2, 1, false)) return;
    image.frames[0].rgba[((size_t)image.frames[0].width * image.frames[0].height - 1) * 4 + 3] = 0;
    image.frames[1].x = vertical ? 1 : 2; image.frames[1].y = vertical ? 2 : 1;
    image.frames[4].x = image.frames[1].x; image.frames[4].y = image.frames[1].y;
    compare(&image, false, XXVIS_RESAMPLE_NEAREST, 3, 3);
    for (unsigned method = 0; method <= XXVIS_RESAMPLE_BOX; ++method)
        for (unsigned size = 2; size <= 6; size += size == 2 ? 1 : 3) compare(&image, true, (xxvis_resample)method, size, size);
    xx_image_free(&image);
}

static void stills_and_ranges(void)
{
    xx_image image;
    xx_image_init(&image); image.width = 3; image.height = 1;
    patch(&image, 0, 0, 3, 1, red, 0, 1); patch(&image, 2, 0, 1, 1, green, 0, 1);
    CHECK(xxvis_crop(&image, 1, 0, 1, 1) == XX_IMAGE_OK);
    CHECK(image.frames[1].width == 1 && image.frames[1].height == 1 && !image.frames[1].x && !image.frames[1].y);
    CHECK(!memcmp(image.frames[1].rgba, "\0\0\0\0", 4));
    xx_image_free(&image);
    xx_image_init(&image); image.width = UINT32_MAX; image.height = 1; image.info.is_animated = true;
    patch(&image, 0, 0, 1, 1, red, 0, 1); patch(&image, -1, 0, 1, 1, green, 2, 1);
    CHECK(xxvis_crop(&image, 0, 0, UINT32_MAX, 1) == XX_IMAGE_OK);
    CHECK(image.width == UINT32_MAX && image.frames[1].x < 0);
    CHECK(xxvis_crop(&image, UINT32_MAX - 1, 0, 1, 1) == XX_IMAGE_OK);
    CHECK(image.width == 1 && image.frames[0].width == 1);
    xx_image_free(&image);
}

static void added_padding(void)
{
    for (unsigned codec = 1; codec <= 2; ++codec) for (unsigned alpha = 0; alpha < 2; ++alpha) {
        xx_image image;
        if (!fixture(&image, codec, false, 2, 1, true)) { xx_image_free(&image); continue; }
        CHECK(xxvis_contain(&image, 7, 5, alpha ? 0xffcc0080u : 0xffcc00ffu, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
        compare(&image, false, XXVIS_RESAMPLE_NEAREST, 3, 3);
        for (unsigned method = 0; method <= XXVIS_RESAMPLE_BOX; ++method)
            compare(&image, true, (xxvis_resample)method, 3, 3);
        xx_image_free(&image);
    }
}

int main(void)
{
    const unsigned disposals[] = {0, 2, 3};
    for (unsigned codec = 0; codec < 4; ++codec) for (unsigned vertical = 0; vertical < 2; ++vertical)
        for (unsigned d = 0; d < 3; ++d) for (unsigned blend = 0; blend < 2; ++blend) for (unsigned partial = 0; partial < 2; ++partial) {
            xx_image image;
            if (!fixture(&image, codec, vertical != 0, disposals[d], blend, partial != 0)) { xx_image_free(&image); continue; }
            compare(&image, false, XXVIS_RESAMPLE_NEAREST, 1, 1);
            compare(&image, false, XXVIS_RESAMPLE_NEAREST, 3, 3);
            for (unsigned method = 0; method <= XXVIS_RESAMPLE_BOX; ++method)
                for (unsigned size = 2; size <= 6; size += size == 2 ? 1 : 3) compare(&image, true, (xxvis_resample)method, size, size);
            xx_image_free(&image);
        }
    last_alpha(false); last_alpha(true); stills_and_ranges(); added_padding();
    printf("crop_animation: %u frames, %u checks, %u failures\n", compared, checks, failures);
    return failures ? 1 : 0;
}
