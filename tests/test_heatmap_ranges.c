/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
#include "xxvis/xxvis.h"
#include <fenv.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned checks, failures, cases;
#define CHECK(c) do { ++checks; if (!(c)) { ++failures; fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

static uint32_t pixel(const xx_image_frame *frame, uint32_t x, uint32_t y)
{
    const uint8_t *p = frame->rgba + ((size_t)y * frame->width + x) * 4;
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static bool matches(uint32_t color, const uint32_t *expected, size_t count)
{
    for (size_t i = 0; i < count; ++i) if (color == expected[i]) return true;
    return false;
}

/* Find the broad data-cell run at mid-height. The narrow scale bar cannot
 * pass the width check. This avoids copying layout or tick computations. */
static uint32_t cell_run(const xx_image_frame *frame, const uint32_t *expected, size_t count, uint32_t *left)
{
    uint32_t start = 0, length = 0, best = 0;
    for (uint32_t x = 0; x <= frame->width; ++x) {
        if (x < frame->width && matches(pixel(frame, x, frame->height / 2), expected, count)) {
            if (!length) start = x;
            ++length;
        } else {
            if (length > best) { best = length; *left = start; }
            length = 0;
        }
    }
    return best;
}

static void check_heatmap(const char *label, xxvis_colormap map, const double *values, size_t count,
                          const double *fractions, size_t finite_count)
{
    xxvis_chart_style style;
    xx_image image;
    uint32_t expected[5], left = 0, length;
    xx_image_status status;
    ++cases;
    CHECK(finite_count <= 5);
    if (finite_count > 5) return;
    xxvis_chart_style_init(&style);
    style.height = 128;
    style.grid = false;
    style.background = 0x113355ffu;
    style.foreground = 0x224466ffu;
    style.colormap = map;
    for (size_t i = 0; i < finite_count; ++i) expected[i] = xxvis_colormap_color(map, fractions[i]);
    xx_image_init(&image);
    feclearexcept(FE_ALL_EXCEPT);
    status = xxvis_chart_heatmap(&image, &style, values, count, 1);
    {
        int raised = fetestexcept(FE_INVALID | FE_DIVBYZERO | FE_OVERFLOW);
        CHECK(!raised);
        if (raised) fprintf(stderr, "%s map %d: floating flags %x, first %.17g, last %.17g\n", label, (int)map, raised, values[0], values[count - 1]);
    }
    CHECK(status == XX_IMAGE_OK);
    if (status != XX_IMAGE_OK) goto done;
    CHECK(image.frame_count == 1 && image.frames[0].rgba);
    if (image.frame_count != 1 || !image.frames[0].rgba) goto done;
    length = cell_run(&image.frames[0], expected, finite_count, &left);
    CHECK(length >= 64);
    if (length < 64) { fprintf(stderr, "%s map %d: cell colors missing\n", label, (int)map); goto done; }
    for (size_t i = 0; i < finite_count; ++i) {
        uint32_t x = left + (uint32_t)((2 * i + 1) * length / (2 * finite_count));
        uint32_t actual = pixel(&image.frames[0], x, image.height / 2);
        CHECK(actual == expected[i]);
        if (actual != expected[i]) fprintf(stderr, "%s map %d cell %zu: %08x expected %08x\n", label, (int)map, i, actual, expected[i]);
    }
done:
    xx_image_free(&image);
}

static void check_reproduction(void)
{
    const double values[][2] = {{0, 1}, {0, 1e-13}};
    for (size_t i = 0; i < 2; ++i) {
        xxvis_chart_style style;
        xx_image image;
        xxvis_chart_style_init(&style);
        style.colormap = XXVIS_COLORMAP_GRAY;
        xx_image_init(&image);
        CHECK(xxvis_chart_heatmap(&image, &style, values[i], 2, 1) == XX_IMAGE_OK);
        if (image.frame_count && image.frames[0].rgba) {
            CHECK(pixel(&image.frames[0], 160, 240) == 0x000000ffu);
            CHECK(pixel(&image.frames[0], 400, 240) == 0xffffffffu);
        }
        xx_image_free(&image);
    }
}

static void check_empty(xxvis_colormap map)
{
    const double missing[] = {NAN, INFINITY, -INFINITY};
    const double fractions[] = {0, .25, .5, .75, 1};
    uint32_t expected[5], left = 0;
    xxvis_chart_style style;
    xx_image image;
    xxvis_chart_style_init(&style);
    style.height = 128;
    style.grid = false;
    style.background = 0x113355ffu;
    style.foreground = 0x224466ffu;
    style.colormap = map;
    for (size_t i = 0; i < 5; ++i) expected[i] = xxvis_colormap_color(map, fractions[i]);
    xx_image_init(&image);
    CHECK(xxvis_chart_heatmap(&image, &style, missing, 3, 1) == XX_IMAGE_OK);
    if (image.frame_count && image.frames[0].rgba) CHECK(cell_run(&image.frames[0], expected, 5, &left) < 64);
    xx_image_free(&image);
}

static void render_axis_chart(xx_image *image, const xxvis_chart_style *style, const double *x, int kind)
{
    const double y[] = {0, 0, 0};
    const double *series[] = {y};
    xx_image_status status;
    if (kind == 0) status = xxvis_chart_scatter(image, style, x, y, 3, 3);
    else if (kind == 1) status = xxvis_chart_series(image, style, x, series, 1, 3, NULL);
    else status = xxvis_chart_hexbin(image, style, x, y, 3, 11);
    CHECK(status == XX_IMAGE_OK);
}

static void check_axis_controls(void)
{
    const double constant[] = {0, 0, 0}, nearby[] = {0, 5e-14, 1e-13};
    xxvis_chart_style style;
    xxvis_chart_style_init(&style);
    style.width = 320;
    style.height = 160;
    style.grid = false;
    for (int kind = 0; kind < 3; ++kind) {
        xx_image first, second;
        xx_image_init(&first);
        xx_image_init(&second);
        render_axis_chart(&first, &style, constant, kind);
        render_axis_chart(&second, &style, nearby, kind);
        CHECK(first.frame_count == 1 && second.frame_count == 1);
        if (first.frame_count == 1 && second.frame_count == 1)
            CHECK(!memcmp(first.frames[0].rgba, second.frames[0].rgba, (size_t)style.width * style.height * 4));
        xx_image_free(&first);
        xx_image_free(&second);
    }
}

int main(void)
{
    double tiny = nextafter(0.0, 1.0), previous_max = nextafter(DBL_MAX, 0.0);
    const double endpoints[] = {0, 1}, reverse[] = {1, 0};
    const double middle[] = {0, .5, 1}, fifths[] = {0, .25, .5, .75, 1};
    const double two_thirds[] = {0, 2.0 / 3.0, 1}, one_third[] = {0, 1.0 / 3.0, 1};
    const double pairs[][2] = {
        {0, 1}, {0, 1e-13}, {1e-13, 2e-13}, {-2e-13, -1e-13}, {-1e-13, 1e-13}, {-1e-13, 0},
        {0, tiny}, {-tiny, 0}, {-tiny, tiny}, {tiny, 2 * tiny}, {-2 * tiny, -tiny},
        {nextafter(DBL_MIN, 0), DBL_MIN}, {previous_max, DBL_MAX}, {-DBL_MAX, -previous_max},
        {1, nextafter(1, 2)}, {DBL_MAX / 2, DBL_MAX}, {-DBL_MAX, -DBL_MAX / 2},
        {-DBL_MAX, DBL_MAX}, {-DBL_MAX, DBL_MAX / 2}, {-DBL_MAX / 2, DBL_MAX},
        {-DBL_MAX, tiny}, {-tiny, DBL_MAX}, {-0.0, DBL_MAX}, {-DBL_MAX, 0}
    };
    const double triples[][3] = {
        {0, tiny, 2 * tiny}, {-tiny, 0, tiny}, {nextafter(previous_max, 0), previous_max, DBL_MAX},
        {DBL_MIN, nextafter(DBL_MIN, INFINITY), nextafter(nextafter(DBL_MIN, INFINITY), INFINITY)},
        {-3, 2, 7}, {-1, 10, 21}, {-3 * tiny, 2 * tiny, 7 * tiny},
        {-DBL_MAX, -DBL_MAX / 4, DBL_MAX / 2}, {-DBL_MAX / 2, DBL_MAX / 4, DBL_MAX}
    };
    const double broad[] = {-DBL_MAX, -DBL_MAX / 2, 0, DBL_MAX / 2, DBL_MAX};
    const double asym_positive[] = {-DBL_MAX, 0, DBL_MAX / 2}, asym_negative[] = {-DBL_MAX / 2, 0, DBL_MAX};
    const double constants[] = {0, -0.0, tiny, -tiny, 1e-13, -1e-13, 1, -1, DBL_MIN, -DBL_MIN, DBL_MAX, -DBL_MAX};
    const double filtered[] = {NAN, 0, 1e-13, INFINITY, -INFINITY};
    const double midpoint[] = {.5, .5};
    CHECK(tiny > 0 && tiny < DBL_MIN && previous_max < DBL_MAX);
    check_reproduction();
    for (int map = XXVIS_COLORMAP_VIRIDIS; map <= XXVIS_COLORMAP_BLUE_RED; ++map) {
        for (size_t i = 0; i < sizeof(pairs) / sizeof(pairs[0]); ++i) {
            double reversed[] = {pairs[i][1], pairs[i][0]};
            check_heatmap("finite endpoints", (xxvis_colormap)map, pairs[i], 2, endpoints, 2);
            check_heatmap("reversed endpoints", (xxvis_colormap)map, reversed, 2, reverse, 2);
        }
        for (size_t i = 0; i < sizeof(triples) / sizeof(triples[0]); ++i)
            check_heatmap("finite midpoint", (xxvis_colormap)map, triples[i], 3, middle, 3);
        check_heatmap("overflowing span", (xxvis_colormap)map, broad, 5, fifths, 5);
        check_heatmap("positive asymmetry", (xxvis_colormap)map, asym_positive, 3, two_thirds, 3);
        check_heatmap("negative asymmetry", (xxvis_colormap)map, asym_negative, 3, one_third, 3);
        for (size_t i = 0; i < sizeof(constants) / sizeof(constants[0]); ++i) {
            double values[] = {constants[i], constants[i]};
            check_heatmap("constant midpoint", (xxvis_colormap)map, values, 2, midpoint, 2);
        }
        check_heatmap("skip nonfinite", (xxvis_colormap)map, filtered, 5, endpoints, 2);
        check_empty((xxvis_colormap)map);
    }
    check_axis_controls();
    printf("heatmap_ranges: %u renders, %u checks, %u failures\n", cases, checks, failures);
    return failures ? 1 : 0;
}
