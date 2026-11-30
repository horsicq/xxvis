/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * Internal drawing primitives shared between xxvis_draw.c and xxvis_chart.c.
 */

#ifndef XXVIS_DRAW_INTERNAL_H
#define XXVIS_DRAW_INTERNAL_H

#include "xxvis/xxvis.h"

typedef struct xv_rect {
    int32_t x;
    int32_t y;
    int32_t w;
    int32_t h;
} xv_rect;

void xv_put_pixel(xx_image_frame *f, const xv_rect *clip, int32_t x, int32_t y, uint32_t rgba);
void xv_fill_rect(xx_image_frame *f, const xv_rect *clip, int32_t x, int32_t y, int32_t w, int32_t h, uint32_t rgba);
void xv_draw_line(xx_image_frame *f, const xv_rect *clip, int32_t x0, int32_t y0, int32_t x1, int32_t y1, uint32_t rgba, uint32_t thickness);
void xv_fill_disc(xx_image_frame *f, const xv_rect *clip, int32_t cx, int32_t cy, uint32_t radius, uint32_t rgba);
void xv_fill_hex_pointy(xx_image_frame *f, const xv_rect *clip, int32_t cx, int32_t cy, uint32_t radius, uint32_t rgba);

#endif /* XXVIS_DRAW_INTERNAL_H */
