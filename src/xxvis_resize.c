/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis size operations: resize, contain and cover.
 */

#include "xxvis_internal.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

static bool xv_rgba_bytes(uint32_t w, uint32_t h, size_t *out)
{
    uint64_t px = (uint64_t)w * (uint64_t)h;
    if (px > (uint64_t)SIZE_MAX / 4U) return false;
    *out = (size_t)(px * 4U);
    return true;
}

static uint8_t xv_clamp_u8(double v)
{
    long r;
    if (v <= 0.0) return 0;
    if (v >= 255.0) return 255;
    r = (long)round(v);
    if (r < 0) return 0;
    if (r > 255) return 255;
    return (uint8_t)r;
}

static uint32_t xv_clamp_idx(int64_t v, uint32_t limit)
{
    if (v <= 0) return 0;
    if ((uint64_t)v >= (uint64_t)limit) return limit - 1U;
    return (uint32_t)v;
}

/* Catmull-Rom cubic kernel (a = -0.5). */
static double xv_catmull_rom(double t)
{
    double a = fabs(t);
    if (a < 1.0) return (1.5 * a - 2.5) * a * a + 1.0;
    if (a < 2.0) return ((-0.5 * a + 2.5) * a - 4.0) * a + 2.0;
    return 0.0;
}

static void xv_write_unpremul(uint8_t *dst, double pr, double pg, double pb, double pa)
{
    uint8_t out_a = xv_clamp_u8(pa * 255.0);
    if (out_a == 0 || pa <= 0.0) {
        dst[0] = 0;
        dst[1] = 0;
        dst[2] = 0;
        dst[3] = 0;
        return;
    }
    dst[0] = xv_clamp_u8(pr / pa);
    dst[1] = xv_clamp_u8(pg / pa);
    dst[2] = xv_clamp_u8(pb / pa);
    dst[3] = out_a;
}

static void xv_resample_nearest(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    for (uint32_t dy = 0; dy < dh; ++dy) {
        double sy_d = floor(((double)dy + 0.5) * (double)sh / (double)dh);
        uint32_t sy = xv_clamp_idx((int64_t)sy_d, sh);
        const uint8_t *srow = src + (size_t)sy * sw * 4U;
        uint8_t *drow = dst + (size_t)dy * dw * 4U;
        for (uint32_t dx = 0; dx < dw; ++dx) {
            double sx_d = floor(((double)dx + 0.5) * (double)sw / (double)dw);
            uint32_t sx = xv_clamp_idx((int64_t)sx_d, sw);
            memcpy(drow + (size_t)dx * 4U, srow + (size_t)sx * 4U, 4U);
        }
    }
}

static void xv_resample_bilinear(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    for (uint32_t dy = 0; dy < dh; ++dy) {
        double sy = ((double)dy + 0.5) * (double)sh / (double)dh - 0.5;
        uint32_t y0, y1;
        double fy;
        if (sy < 0.0) sy = 0.0;
        if (sy > (double)(sh - 1U)) sy = (double)(sh - 1U);
        y0 = (uint32_t)floor(sy);
        y1 = (y0 + 1U < sh) ? (y0 + 1U) : y0;
        fy = sy - (double)y0;

        for (uint32_t dx = 0; dx < dw; ++dx) {
            double sx = ((double)dx + 0.5) * (double)sw / (double)dw - 0.5;
            uint32_t x0, x1;
            double fx, w00, w10, w01, w11;
            const uint8_t *p00, *p10, *p01, *p11;
            double a00, a10, a01, a11, pr, pg, pb, pa;

            if (sx < 0.0) sx = 0.0;
            if (sx > (double)(sw - 1U)) sx = (double)(sw - 1U);
            x0 = (uint32_t)floor(sx);
            x1 = (x0 + 1U < sw) ? (x0 + 1U) : x0;
            fx = sx - (double)x0;

            w00 = (1.0 - fx) * (1.0 - fy);
            w10 = fx * (1.0 - fy);
            w01 = (1.0 - fx) * fy;
            w11 = fx * fy;

            p00 = src + ((size_t)y0 * sw + x0) * 4U;
            p10 = src + ((size_t)y0 * sw + x1) * 4U;
            p01 = src + ((size_t)y1 * sw + x0) * 4U;
            p11 = src + ((size_t)y1 * sw + x1) * 4U;

            a00 = (double)p00[3] / 255.0;
            a10 = (double)p10[3] / 255.0;
            a01 = (double)p01[3] / 255.0;
            a11 = (double)p11[3] / 255.0;

            pr = w00 * p00[0] * a00 + w10 * p10[0] * a10 + w01 * p01[0] * a01 + w11 * p11[0] * a11;
            pg = w00 * p00[1] * a00 + w10 * p10[1] * a10 + w01 * p01[1] * a01 + w11 * p11[1] * a11;
            pb = w00 * p00[2] * a00 + w10 * p10[2] * a10 + w01 * p01[2] * a01 + w11 * p11[2] * a11;
            pa = w00 * a00 + w10 * a10 + w01 * a01 + w11 * a11;

            xv_write_unpremul(dst + ((size_t)dy * dw + dx) * 4U, pr, pg, pb, pa);
        }
    }
}

static void xv_resample_bicubic(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    for (uint32_t dy = 0; dy < dh; ++dy) {
        double sy = ((double)dy + 0.5) * (double)sh / (double)dh - 0.5;
        int64_t iy_base;
        double fy;
        uint32_t iy[4];
        double wy[4];

        if (sy < 0.0) sy = 0.0;
        if (sy > (double)(sh - 1U)) sy = (double)(sh - 1U);
        iy_base = (int64_t)floor(sy);
        fy = sy - (double)iy_base;
        for (int j = 0; j < 4; ++j) {
            iy[j] = xv_clamp_idx(iy_base + (int64_t)j - 1, sh);
            wy[j] = xv_catmull_rom(fy - (double)(j - 1));
        }

        for (uint32_t dx = 0; dx < dw; ++dx) {
            double sx = ((double)dx + 0.5) * (double)sw / (double)dw - 0.5;
            int64_t ix_base;
            double fx;
            uint32_t ix[4];
            double wx[4];
            double pr = 0.0, pg = 0.0, pb = 0.0, pa = 0.0;

            if (sx < 0.0) sx = 0.0;
            if (sx > (double)(sw - 1U)) sx = (double)(sw - 1U);
            ix_base = (int64_t)floor(sx);
            fx = sx - (double)ix_base;
            for (int i = 0; i < 4; ++i) {
                ix[i] = xv_clamp_idx(ix_base + (int64_t)i - 1, sw);
                wx[i] = xv_catmull_rom(fx - (double)(i - 1));
            }

            for (int j = 0; j < 4; ++j) {
                const uint8_t *row = src + (size_t)iy[j] * sw * 4U;
                double row_pr = 0.0, row_pg = 0.0, row_pb = 0.0, row_pa = 0.0;
                for (int i = 0; i < 4; ++i) {
                    const uint8_t *p = row + (size_t)ix[i] * 4U;
                    double a = (double)p[3] / 255.0;
                    double w = wx[i];
                    row_pr += w * p[0] * a;
                    row_pg += w * p[1] * a;
                    row_pb += w * p[2] * a;
                    row_pa += w * a;
                }
                pr += wy[j] * row_pr;
                pg += wy[j] * row_pg;
                pb += wy[j] * row_pb;
                pa += wy[j] * row_pa;
            }

            xv_write_unpremul(dst + ((size_t)dy * dw + dx) * 4U, pr, pg, pb, pa);
        }
    }
}

static void xv_resample_box(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    if (dw >= sw && dh >= sh) {
        xv_resample_nearest(src, sw, sh, dst, dw, dh);
        return;
    }

    for (uint32_t dy = 0; dy < dh; ++dy) {
        double y0, y1;
        uint32_t sy0, sy1;
        bool y_nearest = (dh >= sh);

        if (y_nearest) {
            sy0 = xv_clamp_idx((int64_t)floor(((double)dy + 0.5) * (double)sh / (double)dh), sh);
            sy1 = sy0 + 1U;
            y0 = (double)sy0;
            y1 = (double)sy1;
        } else {
            y0 = (double)dy * (double)sh / (double)dh;
            y1 = (dy + 1U == dh) ? (double)sh : (double)(dy + 1U) * (double)sh / (double)dh;
            sy0 = (uint32_t)floor(y0);
            sy1 = (uint32_t)ceil(y1);
            if (sy1 > sh) sy1 = sh;
            if (sy1 <= sy0) sy1 = sy0 + 1U;
        }

        for (uint32_t dx = 0; dx < dw; ++dx) {
            double x0, x1;
            uint32_t sx0, sx1;
            bool x_nearest = (dw >= sw);
            double pr = 0.0, pg = 0.0, pb = 0.0, pa = 0.0, wsum = 0.0;

            if (x_nearest) {
                sx0 = xv_clamp_idx((int64_t)floor(((double)dx + 0.5) * (double)sw / (double)dw), sw);
                sx1 = sx0 + 1U;
                x0 = (double)sx0;
                x1 = (double)sx1;
            } else {
                x0 = (double)dx * (double)sw / (double)dw;
                x1 = (dx + 1U == dw) ? (double)sw : (double)(dx + 1U) * (double)sw / (double)dw;
                sx0 = (uint32_t)floor(x0);
                sx1 = (uint32_t)ceil(x1);
                if (sx1 > sw) sx1 = sw;
                if (sx1 <= sx0) sx1 = sx0 + 1U;
            }

            for (uint32_t sy = sy0; sy < sy1; ++sy) {
                double wy = y_nearest ? 1.0 : (((double)(sy + 1U) < y1 ? (double)(sy + 1U) : y1) - ((double)sy > y0 ? (double)sy : y0));
                const uint8_t *row;
                if (wy <= 0.0) continue;
                row = src + (size_t)sy * sw * 4U;
                for (uint32_t sx = sx0; sx < sx1; ++sx) {
                    double wx = x_nearest ? 1.0 : (((double)(sx + 1U) < x1 ? (double)(sx + 1U) : x1) - ((double)sx > x0 ? (double)sx : x0));
                    double w, a;
                    const uint8_t *p;
                    if (wx <= 0.0) continue;
                    w = wx * wy;
                    p = row + (size_t)sx * 4U;
                    a = (double)p[3] / 255.0;
                    pr += w * p[0] * a;
                    pg += w * p[1] * a;
                    pb += w * p[2] * a;
                    pa += w * a;
                    wsum += w;
                }
            }

            if (wsum > 0.0) {
                pr /= wsum;
                pg /= wsum;
                pb /= wsum;
                pa /= wsum;
            }
            xv_write_unpremul(dst + ((size_t)dy * dw + dx) * 4U, pr, pg, pb, pa);
        }
    }
}

static void xv_resample_frame(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh, xxvis_resample method)
{
    if (sw == dw && sh == dh) {
        memcpy(dst, src, (size_t)sw * (size_t)sh * 4U);
        return;
    }
    switch (method) {
    case XXVIS_RESAMPLE_NEAREST: xv_resample_nearest(src, sw, sh, dst, dw, dh); break;
    case XXVIS_RESAMPLE_BILINEAR: xv_resample_bilinear(src, sw, sh, dst, dw, dh); break;
    case XXVIS_RESAMPLE_BICUBIC: xv_resample_bicubic(src, sw, sh, dst, dw, dh); break;
    case XXVIS_RESAMPLE_BOX: xv_resample_box(src, sw, sh, dst, dw, dh); break;
    default: break;
    }
}

typedef struct xv_resized_frame {
    uint8_t *rgba;
    uint32_t width;
    uint32_t height;
    int32_t x;
    int32_t y;
} xv_resized_frame;

static void xv_free_resized(xv_resized_frame *rf, size_t count)
{
    if (!rf) return;
    for (size_t i = 0; i < count; ++i) free(rf[i].rgba);
    free(rf);
}

static xx_image_status xv_validate_frames(const xx_image *image)
{
    if (!image || !image->frame_count || !image->frames) return XX_IMAGE_ERR_ARGUMENT;
    for (size_t i = 0; i < image->frame_count; ++i) {
        if (!image->frames[i].width || !image->frames[i].height || !image->frames[i].rgba) return XX_IMAGE_ERR_ARGUMENT;
    }
    return XX_IMAGE_OK;
}

static xx_image_status xv_build_resized(const xx_image *image, uint32_t new_w, uint32_t new_h, xxvis_resample method, xv_resized_frame **out_frames)
{
    uint32_t old_w = image->width ? image->width : image->frames[0].width;
    uint32_t old_h = image->height ? image->height : image->frames[0].height;
    double sx, sy;
    xv_resized_frame *rf;

    if (!old_w || !old_h) return XX_IMAGE_ERR_ARGUMENT;
    sx = (double)new_w / (double)old_w;
    sy = (double)new_h / (double)old_h;

    rf = (xv_resized_frame *)calloc(image->frame_count, sizeof(*rf));
    if (!rf) return XX_IMAGE_ERR_MEMORY;

    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        double fw_d = round((double)f->width * sx);
        double fh_d = round((double)f->height * sy);
        double fx_d = round((double)f->x * sx);
        double fy_d = round((double)f->y * sy);
        size_t bytes = 0;

        if (fw_d > (double)UINT32_MAX || fh_d > (double)UINT32_MAX || fx_d < (double)INT32_MIN || fx_d > (double)INT32_MAX ||
            fy_d < (double)INT32_MIN || fy_d > (double)INT32_MAX) {
            xv_free_resized(rf, i);
            return XX_IMAGE_ERR_ARGUMENT;
        }

        rf[i].width = fw_d < 1.0 ? 1U : (uint32_t)fw_d;
        rf[i].height = fh_d < 1.0 ? 1U : (uint32_t)fh_d;
        rf[i].x = (int32_t)fx_d;
        rf[i].y = (int32_t)fy_d;

        if (!xv_rgba_bytes(rf[i].width, rf[i].height, &bytes)) {
            xv_free_resized(rf, i);
            return XX_IMAGE_ERR_MEMORY;
        }
        rf[i].rgba = (uint8_t *)malloc(bytes);
        if (!rf[i].rgba) {
            xv_free_resized(rf, i);
            return XX_IMAGE_ERR_MEMORY;
        }
        xv_resample_frame(f->rgba, f->width, f->height, rf[i].rgba, rf[i].width, rf[i].height, method);
    }

    *out_frames = rf;
    return XX_IMAGE_OK;
}

static void xv_commit_resized(xx_image *image, xv_resized_frame *rf, uint32_t new_w, uint32_t new_h)
{
    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        free(f->rgba);
        f->rgba = rf[i].rgba;
        f->width = rf[i].width;
        f->height = rf[i].height;
        f->x = rf[i].x;
        f->y = rf[i].y;
    }
    free(rf);
    image->width = new_w;
    image->height = new_h;
}

typedef struct xv_padded_animation {
    xv_resized_frame *frames;
    uint32_t width, height, pad_x, pad_y;
    size_t bytes;
    uint8_t background[4];
} xv_padded_animation;

static bool xv_pad_composed_frame(const uint8_t *rgba, uint32_t width, uint32_t height, size_t frame, void *user)
{
    xv_padded_animation *padding = (xv_padded_animation *)user;
    xv_resized_frame *out = &padding->frames[frame];
    out->rgba = (uint8_t *)malloc(padding->bytes);
    if (!out->rgba) return false;
    out->width = padding->width;
    out->height = padding->height;
    for (size_t p = 0; p < padding->bytes; p += 4) memcpy(out->rgba + p, padding->background, 4);
    for (uint32_t y = 0; y < height; ++y) {
        memcpy(out->rgba + ((size_t)(padding->pad_y + y) * padding->width + padding->pad_x) * 4,
               rgba + (size_t)y * width * 4, (size_t)width * 4);
    }
    return true;
}

/* Replay the resized rectangles before adding padding. Full replacement
 * frames keep disposal confined to the original content, without extending
 * the public image model with a second background or disposal rectangle. */
static xx_image_status xv_build_padded_animation(const xx_image *image, const xv_resized_frame *resized,
                                                uint32_t fit_w, uint32_t fit_h, uint32_t box_w, uint32_t box_h,
                                                uint32_t pad_x, uint32_t pad_y, uint32_t background, size_t box_bytes,
                                                xv_resized_frame **out_frames)
{
    xx_image view = *image;
    xx_image_frame *frames = (xx_image_frame *)calloc(image->frame_count, sizeof(*frames));
    xv_padded_animation padding = {0};
    bool ok;
    padding.frames = (xv_resized_frame *)calloc(image->frame_count, sizeof(*padding.frames));
    if (!frames || !padding.frames) {
        free(frames);
        free(padding.frames);
        return XX_IMAGE_ERR_MEMORY;
    }
    for (size_t i = 0; i < image->frame_count; ++i) {
        frames[i] = image->frames[i];
        frames[i].rgba = resized[i].rgba;
        frames[i].width = resized[i].width;
        frames[i].height = resized[i].height;
        frames[i].x = resized[i].x;
        frames[i].y = resized[i].y;
    }
    view.frames = frames;
    view.width = fit_w;
    view.height = fit_h;
    padding.width = box_w;
    padding.height = box_h;
    padding.pad_x = pad_x;
    padding.pad_y = pad_y;
    padding.bytes = box_bytes;
    padding.background[0] = (uint8_t)(background >> 24);
    padding.background[1] = (uint8_t)(background >> 16);
    padding.background[2] = (uint8_t)(background >> 8);
    padding.background[3] = (uint8_t)background;
    ok = xv_for_each_composed_frame(&view, xv_pad_composed_frame, &padding);
    free(frames);
    if (!ok) {
        xv_free_resized(padding.frames, image->frame_count);
        return XX_IMAGE_ERR_MEMORY;
    }
    *out_frames = padding.frames;
    return XX_IMAGE_OK;
}

xx_image_status xxvis_resize(xx_image *image, uint32_t width, uint32_t height, xxvis_resample method)
{
    uint32_t old_w, old_h, new_w, new_h;
    xv_resized_frame *rf = NULL;
    xx_image_status st;

    st = xv_validate_frames(image);
    if (st != XX_IMAGE_OK) return st;
    if ((width == 0 && height == 0) || width > 65535U || height > 65535U || (unsigned)method > (unsigned)XXVIS_RESAMPLE_BOX) {
        return XX_IMAGE_ERR_ARGUMENT;
    }

    old_w = image->width ? image->width : image->frames[0].width;
    old_h = image->height ? image->height : image->frames[0].height;
    if (!old_w || !old_h) return XX_IMAGE_ERR_ARGUMENT;

    if (width == 0) {
        double rw = round((double)height * (double)old_w / (double)old_h);
        if (rw > 65535.0) return XX_IMAGE_ERR_ARGUMENT;
        new_w = rw < 1.0 ? 1U : (uint32_t)rw;
        new_h = height;
    } else if (height == 0) {
        double rh = round((double)width * (double)old_h / (double)old_w);
        if (rh > 65535.0) return XX_IMAGE_ERR_ARGUMENT;
        new_w = width;
        new_h = rh < 1.0 ? 1U : (uint32_t)rh;
    } else {
        new_w = width;
        new_h = height;
    }

    if (new_w == old_w && new_h == old_h) {
        image->width = new_w;
        image->height = new_h;
        return XX_IMAGE_OK;
    }

    st = xv_build_resized(image, new_w, new_h, method, &rf);
    if (st != XX_IMAGE_OK) return st;
    xv_commit_resized(image, rf, new_w, new_h);
    return XX_IMAGE_OK;
}

xx_image_status xxvis_contain(xx_image *image, uint32_t box_w, uint32_t box_h, uint32_t background, xxvis_resample method)
{
    uint32_t old_w, old_h, fit_w, fit_h, pad_x, pad_y;
    xv_resized_frame *rf = NULL;
    uint8_t *padded0 = NULL;
    size_t box_bytes = 0;
    uint8_t bg[4];
    xx_image_status st;

    st = xv_validate_frames(image);
    if (st != XX_IMAGE_OK) return st;
    if (!box_w || !box_h || box_w > 65535U || box_h > 65535U || (unsigned)method > (unsigned)XXVIS_RESAMPLE_BOX) {
        return XX_IMAGE_ERR_ARGUMENT;
    }

    old_w = image->width ? image->width : image->frames[0].width;
    old_h = image->height ? image->height : image->frames[0].height;
    if (!old_w || !old_h) return XX_IMAGE_ERR_ARGUMENT;

    if ((uint64_t)old_w * box_h >= (uint64_t)box_w * old_h) {
        double rh = round((double)box_w * (double)old_h / (double)old_w);
        fit_w = box_w;
        fit_h = rh < 1.0 ? 1U : (uint32_t)rh;
        if (fit_h > box_h) fit_h = box_h;
    } else {
        double rw = round((double)box_h * (double)old_w / (double)old_h);
        fit_w = rw < 1.0 ? 1U : (uint32_t)rw;
        if (fit_w > box_w) fit_w = box_w;
        fit_h = box_h;
    }

    pad_x = (box_w - fit_w) / 2U;
    pad_y = (box_h - fit_h) / 2U;

    if (xxvis_is_animation(image) && fit_w == box_w && fit_h == box_h) return xxvis_resize(image, fit_w, fit_h, method);

    if (!xv_rgba_bytes(box_w, box_h, &box_bytes)) return XX_IMAGE_ERR_MEMORY;

    st = xv_build_resized(image, fit_w, fit_h, method, &rf);
    if (st != XX_IMAGE_OK) return st;

    if (xxvis_is_animation(image)) {
        xv_resized_frame *padded = NULL;
        st = xv_build_padded_animation(image, rf, fit_w, fit_h, box_w, box_h, pad_x, pad_y, background, box_bytes, &padded);
        xv_free_resized(rf, image->frame_count);
        if (st != XX_IMAGE_OK) return st;
        xv_commit_resized(image, padded, box_w, box_h);
        for (size_t i = 0; i < image->frame_count; ++i) {
            image->frames[i].dispose = 0;
            image->frames[i].blend = 1;
        }
        return XX_IMAGE_OK;
    }

    if (rf[0].width != box_w || rf[0].height != box_h || rf[0].x != 0 || rf[0].y != 0) {
        size_t total_px = (size_t)box_w * (size_t)box_h;
        padded0 = (uint8_t *)malloc(box_bytes);
        if (!padded0) {
            xv_free_resized(rf, image->frame_count);
            return XX_IMAGE_ERR_MEMORY;
        }
        bg[0] = (uint8_t)(background >> 24);
        bg[1] = (uint8_t)(background >> 16);
        bg[2] = (uint8_t)(background >> 8);
        bg[3] = (uint8_t)background;
        if (background == 0) {
            memset(padded0, 0, box_bytes);
        } else {
            for (size_t p = 0; p < total_px; ++p) memcpy(padded0 + p * 4U, bg, 4U);
        }

        {
            int64_t ox = (int64_t)pad_x + rf[0].x;
            int64_t oy = (int64_t)pad_y + rf[0].y;
            int64_t l = ox > 0 ? ox : 0;
            int64_t t = oy > 0 ? oy : 0;
            int64_t r = ox + (int64_t)rf[0].width;
            int64_t b = oy + (int64_t)rf[0].height;
            if (r > (int64_t)box_w) r = (int64_t)box_w;
            if (b > (int64_t)box_h) b = (int64_t)box_h;
            if (r > l && b > t) {
                for (int64_t row = t; row < b; ++row) {
                    memcpy(padded0 + ((size_t)row * box_w + (size_t)l) * 4U,
                           rf[0].rgba + ((size_t)(row - oy) * rf[0].width + (size_t)(l - ox)) * 4U,
                           (size_t)(r - l) * 4U);
                }
            }
        }

        free(rf[0].rgba);
        rf[0].rgba = padded0;
        rf[0].width = box_w;
        rf[0].height = box_h;
        rf[0].x = 0;
        rf[0].y = 0;
    }

    for (size_t i = 1; i < image->frame_count; ++i) {
        int64_t nx = (int64_t)rf[i].x + (int64_t)pad_x;
        int64_t ny = (int64_t)rf[i].y + (int64_t)pad_y;
        if (nx < INT32_MIN || nx > INT32_MAX || ny < INT32_MIN || ny > INT32_MAX) {
            xv_free_resized(rf, image->frame_count);
            return XX_IMAGE_ERR_ARGUMENT;
        }
        rf[i].x = (int32_t)nx;
        rf[i].y = (int32_t)ny;
    }

    xv_commit_resized(image, rf, box_w, box_h);
    return XX_IMAGE_OK;
}

xx_image_status xxvis_cover(xx_image *image, uint32_t box_w, uint32_t box_h, xxvis_resample method)
{
    uint32_t old_w, old_h, cov_w, cov_h, crop_x, crop_y;
    xv_resized_frame *rf = NULL;
    xv_resized_frame *cropped = NULL;
    xx_image_status st;

    st = xv_validate_frames(image);
    if (st != XX_IMAGE_OK) return st;
    if (!box_w || !box_h || box_w > 65535U || box_h > 65535U || (unsigned)method > (unsigned)XXVIS_RESAMPLE_BOX) {
        return XX_IMAGE_ERR_ARGUMENT;
    }

    old_w = image->width ? image->width : image->frames[0].width;
    old_h = image->height ? image->height : image->frames[0].height;
    if (!old_w || !old_h) return XX_IMAGE_ERR_ARGUMENT;

    if ((uint64_t)old_w * box_h >= (uint64_t)box_w * old_h) {
        double rw = round((double)box_h * (double)old_w / (double)old_h);
        if (rw > 65535.0) return XX_IMAGE_ERR_ARGUMENT;
        cov_w = rw < (double)box_w ? box_w : (uint32_t)rw;
        cov_h = box_h;
    } else {
        double rh = round((double)box_w * (double)old_h / (double)old_w);
        if (rh > 65535.0) return XX_IMAGE_ERR_ARGUMENT;
        cov_w = box_w;
        cov_h = rh < (double)box_h ? box_h : (uint32_t)rh;
    }

    crop_x = (cov_w - box_w) / 2U;
    crop_y = (cov_h - box_h) / 2U;

    st = xv_build_resized(image, cov_w, cov_h, method, &rf);
    if (st != XX_IMAGE_OK) return st;

    if (cov_w == box_w && cov_h == box_h) {
        xv_commit_resized(image, rf, box_w, box_h);
        return XX_IMAGE_OK;
    }

    cropped = (xv_resized_frame *)calloc(image->frame_count, sizeof(*cropped));
    if (!cropped) {
        xv_free_resized(rf, image->frame_count);
        return XX_IMAGE_ERR_MEMORY;
    }

    for (size_t i = 0; i < image->frame_count; ++i) {
        const xv_resized_frame *f = &rf[i];
        int64_t l = f->x > (int64_t)crop_x ? f->x : (int64_t)crop_x;
        int64_t t = f->y > (int64_t)crop_y ? f->y : (int64_t)crop_y;
        int64_t r = (int64_t)f->x + f->width;
        int64_t b = (int64_t)f->y + f->height;
        size_t bytes = 0;

        if (r > (int64_t)crop_x + box_w) r = (int64_t)crop_x + box_w;
        if (b > (int64_t)crop_y + box_h) b = (int64_t)crop_y + box_h;

        if (r > l && b > t) {
            cropped[i].width = (uint32_t)(r - l);
            cropped[i].height = (uint32_t)(b - t);
            cropped[i].x = (int32_t)(l - (int64_t)crop_x);
            cropped[i].y = (int32_t)(t - (int64_t)crop_y);
        } else {
            cropped[i].width = 1U;
            cropped[i].height = 1U;
            cropped[i].x = 0;
            cropped[i].y = 0;
        }

        if (!xv_rgba_bytes(cropped[i].width, cropped[i].height, &bytes)) {
            xv_free_resized(cropped, i);
            xv_free_resized(rf, image->frame_count);
            return XX_IMAGE_ERR_MEMORY;
        }
        cropped[i].rgba = (uint8_t *)calloc(bytes, 1U);
        if (!cropped[i].rgba) {
            xv_free_resized(cropped, i);
            xv_free_resized(rf, image->frame_count);
            return XX_IMAGE_ERR_MEMORY;
        }

        if (r > l && b > t) {
            for (int64_t row = t; row < b; ++row) {
                memcpy(cropped[i].rgba + (size_t)(row - t) * cropped[i].width * 4U,
                       f->rgba + ((size_t)(row - f->y) * f->width + (size_t)(l - f->x)) * 4U,
                       (size_t)(r - l) * 4U);
            }
        }
    }

    xv_free_resized(rf, image->frame_count);
    xv_commit_resized(image, cropped, box_w, box_h);
    return XX_IMAGE_OK;
}
