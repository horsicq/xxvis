/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * Text rendering and clipped alpha-blended 2D drawing primitives for xxvis.
 */

#include "xxvis/xxvis.h"
#include "xxvis_draw_internal.h"
#include "xxvis_font8x8.inc"

#include <math.h>
#include <stdlib.h>
#include <string.h>

static void xv_blend_px(uint8_t *d, uint8_t sr, uint8_t sg, uint8_t sb, uint8_t sa)
{
    if (sa == 255) {
        d[0] = sr;
        d[1] = sg;
        d[2] = sb;
        d[3] = 255;
    } else if (sa) {
        unsigned a = sa, ia = 255u - a, da = d[3];
        unsigned oa = a + da * ia / 255u;
        if (oa) {
            d[0] = (uint8_t)((sr * a + d[0] * da * ia / 255u) / oa);
            d[1] = (uint8_t)((sg * a + d[1] * da * ia / 255u) / oa);
            d[2] = (uint8_t)((sb * a + d[2] * da * ia / 255u) / oa);
        } else {
            d[0] = d[1] = d[2] = 0;
        }
        d[3] = (uint8_t)oa;
    }
}

static bool xv_clip_bounds(const xx_image_frame *f, const xv_rect *clip, int64_t *cx0, int64_t *cy0, int64_t *cx1, int64_t *cy1)
{
    int64_t x0, y0, x1, y1;
    if (!f || !f->rgba || !f->width || !f->height) return false;
    x0 = 0;
    y0 = 0;
    x1 = (int64_t)f->width;
    y1 = (int64_t)f->height;
    if (clip) {
        int64_t rx1 = (int64_t)clip->x + clip->w;
        int64_t ry1 = (int64_t)clip->y + clip->h;
        if (clip->x > x0) x0 = clip->x;
        if (clip->y > y0) y0 = clip->y;
        if (rx1 < x1) x1 = rx1;
        if (ry1 < y1) y1 = ry1;
    }
    if (x0 >= x1 || y0 >= y1) return false;
    *cx0 = x0;
    *cy0 = y0;
    *cx1 = x1;
    *cy1 = y1;
    return true;
}

static void xv_put_px_clipped(xx_image_frame *f, int64_t cx0, int64_t cy0, int64_t cx1, int64_t cy1, int64_t x, int64_t y, uint8_t sr, uint8_t sg, uint8_t sb,
                              uint8_t sa)
{
    if (x >= cx0 && x < cx1 && y >= cy0 && y < cy1) xv_blend_px(f->rgba + ((size_t)y * f->width + (size_t)x) * 4, sr, sg, sb, sa);
}

void xv_put_pixel(xx_image_frame *f, const xv_rect *clip, int32_t x, int32_t y, uint32_t rgba)
{
    int64_t cx0, cy0, cx1, cy1;
    uint8_t sa = (uint8_t)(rgba & 0xFFu);
    if (!sa || !xv_clip_bounds(f, clip, &cx0, &cy0, &cx1, &cy1)) return;
    xv_put_px_clipped(f, cx0, cy0, cx1, cy1, x, y, (uint8_t)(rgba >> 24), (uint8_t)(rgba >> 16), (uint8_t)(rgba >> 8), sa);
}

static void xv_fill_rect_i64(xx_image_frame *f, int64_t cx0, int64_t cy0, int64_t cx1, int64_t cy1, int64_t x, int64_t y, int64_t w, int64_t h, uint32_t rgba)
{
    int64_t x0, y0, x1, y1;
    uint8_t sr = (uint8_t)(rgba >> 24), sg = (uint8_t)(rgba >> 16), sb = (uint8_t)(rgba >> 8), sa = (uint8_t)(rgba & 0xFFu);
    if (w <= 0 || h <= 0 || !sa) return;
    x0 = x > cx0 ? x : cx0;
    y0 = y > cy0 ? y : cy0;
    x1 = (x + w) < cx1 ? (x + w) : cx1;
    y1 = (y + h) < cy1 ? (y + h) : cy1;
    if (x0 >= x1 || y0 >= y1) return;
    if (sa == 255) {
        for (int64_t py = y0; py < y1; ++py) {
            uint8_t *row = f->rgba + ((size_t)py * f->width + (size_t)x0) * 4;
            for (int64_t px = x0; px < x1; ++px, row += 4) {
                row[0] = sr;
                row[1] = sg;
                row[2] = sb;
                row[3] = 255;
            }
        }
    } else {
        for (int64_t py = y0; py < y1; ++py) {
            uint8_t *row = f->rgba + ((size_t)py * f->width + (size_t)x0) * 4;
            for (int64_t px = x0; px < x1; ++px, row += 4) xv_blend_px(row, sr, sg, sb, sa);
        }
    }
}

void xv_fill_rect(xx_image_frame *f, const xv_rect *clip, int32_t x, int32_t y, int32_t w, int32_t h, uint32_t rgba)
{
    int64_t cx0, cy0, cx1, cy1;
    if (w <= 0 || h <= 0 || !(rgba & 0xFFu) || !xv_clip_bounds(f, clip, &cx0, &cy0, &cx1, &cy1)) return;
    xv_fill_rect_i64(f, cx0, cy0, cx1, cy1, x, y, w, h, rgba);
}

static unsigned xv_outcode(double x, double y, double xmin, double ymin, double xmax, double ymax)
{
    unsigned code = 0;
    if (x < xmin) code |= 1u;
    else if (x > xmax) code |= 2u;
    if (y < ymin) code |= 4u;
    else if (y > ymax) code |= 8u;
    return code;
}

static bool xv_clip_segment(double *x0, double *y0, double *x1, double *y1, double xmin, double ymin, double xmax, double ymax)
{
    unsigned c0 = xv_outcode(*x0, *y0, xmin, ymin, xmax, ymax);
    unsigned c1 = xv_outcode(*x1, *y1, xmin, ymin, xmax, ymax);
    for (int iter = 0; iter < 16; ++iter) {
        if (!(c0 | c1)) return true;
        if (c0 & c1) return false;
        {
            unsigned out = c0 ? c0 : c1;
            double x = 0.0, y = 0.0;
            double dx = *x1 - *x0, dy = *y1 - *y0;
            if (out & 8u) {
                x = *x0 + (dy != 0.0 ? dx * (ymax - *y0) / dy : 0.0);
                y = ymax;
            } else if (out & 4u) {
                x = *x0 + (dy != 0.0 ? dx * (ymin - *y0) / dy : 0.0);
                y = ymin;
            } else if (out & 2u) {
                y = *y0 + (dx != 0.0 ? dy * (xmax - *x0) / dx : 0.0);
                x = xmax;
            } else {
                y = *y0 + (dx != 0.0 ? dy * (xmin - *x0) / dx : 0.0);
                x = xmin;
            }
            if (out == c0) {
                *x0 = x;
                *y0 = y;
                c0 = xv_outcode(x, y, xmin, ymin, xmax, ymax);
            } else {
                *x1 = x;
                *y1 = y;
                c1 = xv_outcode(x, y, xmin, ymin, xmax, ymax);
            }
        }
    }
    return false;
}

static bool xv_brush_hit(int64_t dx, int64_t dy, uint32_t thickness)
{
    if (thickness <= 1) return dx == 0 && dy == 0;
    if (thickness == 2) return (dx == 0 || dx == 1) && (dy == 0 || dy == 1);
    if (thickness & 1u) {
        int64_t r = (int64_t)(thickness / 2u);
        return dx * dx + dy * dy <= r * r;
    } else {
        int64_t ux = 2 * dx - 1;
        int64_t uy = 2 * dy - 1;
        int64_t lim = (int64_t)thickness;
        return ux * ux + uy * uy <= lim * lim;
    }
}

void xv_draw_line(xx_image_frame *f, const xv_rect *clip, int32_t x0, int32_t y0, int32_t x1, int32_t y1, uint32_t rgba, uint32_t thickness)
{
    int64_t cx0, cy0, cx1, cy1;
    uint8_t sr = (uint8_t)(rgba >> 24), sg = (uint8_t)(rgba >> 16), sb = (uint8_t)(rgba >> 8), sa = (uint8_t)(rgba & 0xFFu);
    double fx0 = (double)x0, fy0 = (double)y0, fx1 = (double)x1, fy1 = (double)y1;
    int64_t px0, py0, px1, py1, dx, dy, sx, sy, err;
    int64_t bmin, bmax, prev_x = 0, prev_y = 0;
    bool has_prev = false;
    if (!sa || !xv_clip_bounds(f, clip, &cx0, &cy0, &cx1, &cy1)) return;
    if (thickness == 0) thickness = 1;
    if (thickness > 256) thickness = 256;
    if (thickness == 1) {
        bmin = 0;
        bmax = 0;
    } else if (thickness == 2) {
        bmin = 0;
        bmax = 1;
    } else if (thickness & 1u) {
        int64_t r = (int64_t)(thickness / 2u);
        bmin = -r;
        bmax = r;
    } else {
        int64_t r = (int64_t)(thickness / 2u);
        bmin = -r + 1;
        bmax = r;
    }
    {
        double pad = (double)(thickness + 1);
        if (!xv_clip_segment(&fx0, &fy0, &fx1, &fy1, (double)cx0 - pad, (double)cy0 - pad, (double)(cx1 - 1) + pad, (double)(cy1 - 1) + pad)) return;
    }
    px0 = (int64_t)llround(fx0);
    py0 = (int64_t)llround(fy0);
    px1 = (int64_t)llround(fx1);
    py1 = (int64_t)llround(fy1);
    dx = px1 >= px0 ? px1 - px0 : px0 - px1;
    dy = py1 >= py0 ? py1 - py0 : py0 - py1;
    sx = px0 < px1 ? 1 : -1;
    sy = py0 < py1 ? 1 : -1;
    err = dx - dy;
    for (;;) {
        if (thickness == 1) {
            xv_put_px_clipped(f, cx0, cy0, cx1, cy1, px0, py0, sr, sg, sb, sa);
        } else {
            for (int64_t oy = bmin; oy <= bmax; ++oy) {
                for (int64_t ox = bmin; ox <= bmax; ++ox) {
                    if (!xv_brush_hit(ox, oy, thickness)) continue;
                    if (has_prev && xv_brush_hit(px0 + ox - prev_x, py0 + oy - prev_y, thickness)) continue;
                    xv_put_px_clipped(f, cx0, cy0, cx1, cy1, px0 + ox, py0 + oy, sr, sg, sb, sa);
                }
            }
            prev_x = px0;
            prev_y = py0;
            has_prev = true;
        }
        if (px0 == px1 && py0 == py1) break;
        {
            int64_t e2 = 2 * err;
            if (e2 > -dy) {
                err -= dy;
                px0 += sx;
            }
            if (e2 < dx) {
                err += dx;
                py0 += sy;
            }
        }
    }
}

void xv_fill_disc(xx_image_frame *f, const xv_rect *clip, int32_t cx, int32_t cy, uint32_t radius, uint32_t rgba)
{
    int64_t cx0, cy0, cx1, cy1, r, r2, x0, y0, x1, y1;
    uint8_t sr = (uint8_t)(rgba >> 24), sg = (uint8_t)(rgba >> 16), sb = (uint8_t)(rgba >> 8), sa = (uint8_t)(rgba & 0xFFu);
    if (!sa || !xv_clip_bounds(f, clip, &cx0, &cy0, &cx1, &cy1)) return;
    r = (int64_t)radius;
    r2 = r * r;
    x0 = (int64_t)cx - r;
    y0 = (int64_t)cy - r;
    x1 = (int64_t)cx + r + 1;
    y1 = (int64_t)cy + r + 1;
    if (x0 < cx0) x0 = cx0;
    if (y0 < cy0) y0 = cy0;
    if (x1 > cx1) x1 = cx1;
    if (y1 > cy1) y1 = cy1;
    for (int64_t py = y0; py < y1; ++py) {
        int64_t dy = py - cy;
        int64_t dy2 = dy * dy;
        uint8_t *row = f->rgba + ((size_t)py * f->width + (size_t)x0) * 4;
        for (int64_t px = x0; px < x1; ++px, row += 4) {
            int64_t dx = px - cx;
            if (dx * dx + dy2 <= r2) xv_blend_px(row, sr, sg, sb, sa);
        }
    }
}

void xv_fill_hex_pointy(xx_image_frame *f, const xv_rect *clip, int32_t cx, int32_t cy, uint32_t radius, uint32_t rgba)
{
    static const double k_half_sqrt3 = 0.86602540378443864676;
    static const double k_inv_sqrt3 = 0.57735026918962576451;
    int64_t cx0, cy0, cx1, cy1, hw, hh, x0, y0, x1, y1;
    double r, max_x, lim;
    uint8_t sr = (uint8_t)(rgba >> 24), sg = (uint8_t)(rgba >> 16), sb = (uint8_t)(rgba >> 8), sa = (uint8_t)(rgba & 0xFFu);
    if (!sa || !xv_clip_bounds(f, clip, &cx0, &cy0, &cx1, &cy1)) return;
    r = (double)(radius ? radius : 1u);
    max_x = k_half_sqrt3 * r + 0.35;
    lim = r + 0.35;
    hw = (int64_t)ceil(max_x);
    hh = (int64_t)ceil(lim);
    x0 = (int64_t)cx - hw;
    y0 = (int64_t)cy - hh;
    x1 = (int64_t)cx + hw + 1;
    y1 = (int64_t)cy + hh + 1;
    if (x0 < cx0) x0 = cx0;
    if (y0 < cy0) y0 = cy0;
    if (x1 > cx1) x1 = cx1;
    if (y1 > cy1) y1 = cy1;
    for (int64_t py = y0; py < y1; ++py) {
        double ady = fabs((double)(py - cy));
        uint8_t *row = f->rgba + ((size_t)py * f->width + (size_t)x0) * 4;
        for (int64_t px = x0; px < x1; ++px, row += 4) {
            double adx = fabs((double)(px - cx));
            if (adx <= max_x && adx * k_inv_sqrt3 + ady <= lim) xv_blend_px(row, sr, sg, sb, sa);
        }
    }
}

/* Decodes one UTF-8 character or newline from *p and advances *p.
 * Returns -1 on '\n', otherwise a glyph index in 0..94 (non-ASCII / invalid -> '?'). */
static int xv_next_glyph(const char **p)
{
    const unsigned char *s = (const unsigned char *)(*p);
    unsigned char c = s[0];
    if (c == '\n') {
        *p += 1;
        return -1;
    }
    if (c < 0x80u) {
        *p += 1;
        if (c >= 32u && c <= 126u) return (int)(c - 32u);
        return (int)('?' - 32);
    }
    if (c >= 0xC2u && c <= 0xDFu) {
        if ((s[1] & 0xC0u) == 0x80u) {
            *p += 2;
            return (int)('?' - 32);
        }
    } else if (c >= 0xE0u && c <= 0xEFu) {
        if ((s[1] & 0xC0u) == 0x80u && (s[2] & 0xC0u) == 0x80u) {
            if (!((c == 0xE0u && s[1] < 0xA0u) || (c == 0xEDu && s[1] > 0x9Fu))) {
                *p += 3;
                return (int)('?' - 32);
            }
        }
    } else if (c >= 0xF0u && c <= 0xF4u) {
        if ((s[1] & 0xC0u) == 0x80u && (s[2] & 0xC0u) == 0x80u && (s[3] & 0xC0u) == 0x80u) {
            if (!((c == 0xF0u && s[1] < 0x90u) || (c == 0xF4u && s[1] > 0x8Fu))) {
                *p += 4;
                return (int)('?' - 32);
            }
        }
    }
    *p += 1;
    return (int)('?' - 32);
}

void xxvis_text_size(const char *text, uint32_t scale, uint32_t *width, uint32_t *height)
{
    uint64_t cols = 0, max_cols = 0, lines = 0;
    const char *p = text;
    if (!text || !*text || scale < 1 || scale > 16) {
        if (width) *width = 0;
        if (height) *height = 0;
        return;
    }
    lines = 1;
    while (*p) {
        if (xv_next_glyph(&p) < 0) {
            if (cols > max_cols) max_cols = cols;
            cols = 0;
            ++lines;
        } else {
            ++cols;
        }
    }
    if (cols > max_cols) max_cols = cols;
    if (width) {
        uint64_t w = max_cols <= (UINT64_MAX / 8u) / scale ? max_cols * 8u * scale : UINT32_MAX;
        *width = w > UINT32_MAX ? UINT32_MAX : (uint32_t)w;
    }
    if (height) {
        uint64_t h = (lines - 1u) <= (UINT64_MAX - 8u) / 10u ? ((lines - 1u) * 10u + 8u) : UINT32_MAX;
        h = h <= UINT64_MAX / scale ? h * scale : UINT32_MAX;
        *height = h > UINT32_MAX ? UINT32_MAX : (uint32_t)h;
    }
}

xx_image_status xxvis_draw_text(xx_image *image, int32_t x, int32_t y, const char *text, uint32_t rgba, uint32_t scale)
{
    if (!image || !text || scale < 1 || scale > 16) return XX_IMAGE_ERR_ARGUMENT;
    if (image->frame_count && !image->frames) return XX_IMAGE_ERR_ARGUMENT;
    if (!*text || !(rgba & 0xFFu)) return XX_IMAGE_OK;
    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        int64_t cx0, cy0, cx1, cy1;
        int64_t fx0, gy, gx;
        const char *p = text;
        bool past_right = false;
        if (!xv_clip_bounds(f, NULL, &cx0, &cy0, &cx1, &cy1)) continue;
        fx0 = (int64_t)x - f->x;
        gx = fx0;
        gy = (int64_t)y - f->y;
        while (*p) {
            int idx = xv_next_glyph(&p);
            if (idx < 0) {
                gx = fx0;
                past_right = false;
                if (gy > INT64_MAX - 10 * (int64_t)scale) break;
                gy += 10 * (int64_t)scale;
                if (gy >= cy1) break;
                continue;
            }
            if (past_right) continue;
            if (gx >= cx1) {
                past_right = true;
                continue;
            }
            if (gy + 8 * (int64_t)scale > cy0 && gy < cy1 && gx + 8 * (int64_t)scale > cx0) {
                const uint8_t *g = xv_font8x8[idx];
                for (int r = 0; r < 8; ++r) {
                    uint8_t bits = g[r];
                    int64_t py;
                    if (!bits) continue;
                    py = gy + (int64_t)r * (int64_t)scale;
                    if (py + (int64_t)scale <= cy0 || py >= cy1) continue;
                    for (int c = 0; c < 8; ++c) {
                        if (bits & (0x80u >> c))
                            xv_fill_rect_i64(f, cx0, cy0, cx1, cy1, gx + (int64_t)c * (int64_t)scale, py, (int64_t)scale, (int64_t)scale, rgba);
                    }
                }
            }
            gx += 8 * (int64_t)scale;
        }
    }
    return XX_IMAGE_OK;
}
