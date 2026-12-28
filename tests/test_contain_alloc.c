/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
/* Compile the production resize implementation with deterministic allocation
 * failures; normal pixel regressions link against the regular library. */
#include "../src/xxvis_internal.h"
#include "xxfclib/formats/image/xx_image_codec.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks, failures;
#define CHECK(c) do { ++checks; if (!(c)) { ++failures; fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)
static void *owned[64];
static size_t attempts, fail_at, live;

static void *record_alloc(void *pointer)
{
    if (!pointer) return NULL;
    for (size_t i = 0; i < 64; ++i) if (!owned[i]) { owned[i] = pointer; ++live; return pointer; }
    CHECK(false);
    free(pointer);
    return NULL;
}

static void *fail_malloc(size_t size)
{
    if (++attempts == fail_at) return NULL;
    return record_alloc(malloc(size));
}

static void *fail_calloc(size_t count, size_t size)
{
    if (++attempts == fail_at) return NULL;
    return record_alloc(calloc(count, size));
}

static void fail_free(void *pointer)
{
    for (size_t i = 0; i < 64; ++i) if (pointer && owned[i] == pointer) { owned[i] = NULL; --live; break; }
    free(pointer);
}

#define malloc fail_malloc
#define calloc fail_calloc
#define free fail_free
#include "../src/xxvis_resize.c"
#undef malloc
#undef calloc
#undef free

static bool init_image(xx_image *image)
{
    xx_image_init(image);
    image->width = image->height = 1;
    image->loop_count = 9;
    for (size_t i = 0; i < 3; ++i) {
        xx_image_frame *frame = xx_image_add_frame(image, 1, 1);
        CHECK(frame != NULL);
        if (!frame) { xx_image_free(image); return false; }
        frame->delay_ms = 10 + (uint32_t)i;
        frame->rgba[0] = (uint8_t)(i * 37);
        frame->rgba[1] = (uint8_t)(i * 71);
        frame->rgba[2] = 100;
        frame->rgba[3] = 255;
    }
    return true;
}

int main(void)
{
    xx_image image, saved;
    xx_image_frame frames[3];
    uint8_t pixels[3][4];
    size_t count;
    if (!init_image(&image)) return 1;
    CHECK(xxvis_contain(&image, 3, 1, 0x0000ffffu, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_OK);
    count = attempts;
    CHECK(count > 1);
    for (size_t i = 0; i < 3; ++i) { fail_free(image.frames[i].rgba); image.frames[i].rgba = NULL; }
    xx_image_free(&image);
    CHECK(live == 0);

    for (size_t failure = 1; failure <= count; ++failure) {
        if (!init_image(&image)) return 1;
        memcpy(&saved, &image, sizeof(saved));
        memcpy(frames, image.frames, sizeof(frames));
        for (size_t i = 0; i < 3; ++i) memcpy(pixels[i], image.frames[i].rgba, 4);
        attempts = 0;
        fail_at = failure;
        CHECK(xxvis_contain(&image, 3, 1, 0x0000ffffu, XXVIS_RESAMPLE_NEAREST) == XX_IMAGE_ERR_MEMORY);
        CHECK(attempts == failure && live == 0);
        CHECK(!memcmp(&image, &saved, sizeof(image)));
        CHECK(!memcmp(image.frames, frames, sizeof(frames)));
        for (size_t i = 0; i < 3; ++i) CHECK(!memcmp(pixels[i], image.frames[i].rgba, 4));
        fail_at = 0;
        xx_image_free(&image);
    }
    printf("contain_alloc: %zu allocation failures, %u checks, %u failures\n", count, checks, failures);
    return failures ? 1 : 0;
}
