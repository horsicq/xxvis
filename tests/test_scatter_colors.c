/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
#include "xxvis/xxvis.h"
#include <stdio.h>

static int failures;
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)

static void expect_scatter(const char *label, xxvis_chart_style *style, const uint32_t *expected, size_t count)
{
    double x[10], y[10] = {0};
    xx_image image;
    size_t point = 0;
    uint32_t last_color = 0;
    bool inside_point = false;
    xx_image_status status;
    if (count > sizeof(x) / sizeof(x[0])) { CHECK(0); return; }
    for (size_t i = 0; i < count; ++i) x[i] = (double)i;
    xx_image_init(&image);
    status = xxvis_chart_scatter(&image, style, x, y, count, 3);
    CHECK(status == XX_IMAGE_OK);
    if (status != XX_IMAGE_OK) { xx_image_free(&image); return; }
    CHECK(image.frame_count == 1 && image.frames && image.frames[0].rgba);
    if (image.frame_count == 1 && image.frames && image.frames[0].rgba) {
        const xx_image_frame *frame = &image.frames[0];
        CHECK(frame->width == style->width && frame->height == style->height);
        /* Discs occupy separated columns. Locate them by their pixels rather
         * than duplicating chart margins, tick placement or axis scaling. */
        for (uint32_t column = 0; column < frame->width; ++column) {
            uint32_t color = 0;
            for (uint32_t row = 0; row < frame->height; ++row) {
                const uint8_t *p = frame->rgba + ((size_t)row * frame->width + column) * 4;
                uint32_t pixel = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
                if (pixel == style->background || pixel == style->foreground) continue;
                if (!color) color = pixel;
                CHECK(pixel == color);
            }
            if (!color) {
                inside_point = false;
            } else if (!inside_point) {
                CHECK(point < count);
                if (point < count && color != expected[point]) {
                    fprintf(stderr, "%s point %zu: %08x expected %08x\n", label, point, (unsigned)color, (unsigned)expected[point]);
                    failures++;
                }
                ++point;
                inside_point = true;
                last_color = color;
            } else {
                CHECK(color == last_color);
            }
        }
        CHECK(point == count);
    }
    xx_image_free(&image);
}

int main(void)
{
    static const uint32_t defaults[] = {
        0x1f77b4ffu, 0xff7f0effu, 0x2ca02cffu, 0xd62728ffu,
        0x9467bdffu, 0x8c564bffu, 0xe377c2ffu, 0x17becfffu,
        0x1f77b4ffu, 0xff7f0effu
    };
    static const uint32_t custom[] = {0x123456ffu, 0x654321ffu, 0xabcdefffu};
    static const uint32_t custom_expected[] = {
        0x123456ffu, 0x654321ffu, 0xabcdefffu, 0x123456ffu,
        0x654321ffu, 0xabcdefffu, 0x123456ffu
    };
    static const uint32_t single_expected[] = {0x123456ffu, 0x123456ffu, 0x123456ffu};
    xxvis_chart_style style;
    xxvis_chart_style_init(&style);
    style.height = 128;
    style.grid = false;
    expect_scatter("default cycle", &style, defaults, 10);
    style.colors = custom;
    style.color_count = 3;
    expect_scatter("custom cycle", &style, custom_expected, 7);
    style.color_count = 1;
    expect_scatter("single color", &style, single_expected, 3);
    style.color_count = 0;
    expect_scatter("empty custom palette", &style, defaults, 10);
    style.colors = NULL;
    style.color_count = 3;
    expect_scatter("null custom palette", &style, defaults, 10);
    if (failures) { fprintf(stderr, "test_scatter_colors: %d failures\n", failures); return 1; }
    puts("test_scatter_colors: ok");
    return 0;
}
