/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis size operations: resize, contain and cover.
 */

#include "xxvis_internal.h"
#include "xxfclib/formats/image/xx_image_codec.h"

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

/* floor((position + 0.5) * source / target), without floating rounding. */
static uint32_t xv_nearest_index(uint32_t position, uint32_t source, uint32_t target)
{
    return (uint32_t)(((uint64_t)position * source + source / 2U) / target);
}

static void xv_resample_nearest(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    for (uint32_t dy = 0; dy < dh; ++dy) {
        uint32_t sy = xv_nearest_index(dy, sh, dh);
        const uint8_t *srow = src + (size_t)sy * sw * 4U;
        uint8_t *drow = dst + (size_t)dy * dw * 4U;
        for (uint32_t dx = 0; dx < dw; ++dx) {
            uint32_t sx = xv_nearest_index(dx, sw, dw);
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

void xv_resample_box(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    if (dw >= sw && dh >= sh) {
        xv_resample_nearest(src, sw, sh, dst, dw, dh);
        return;
    }

    for (uint32_t dy = 0; dy < dh; ++dy) {
        uint64_t y0 = 0, y1 = 0;
        uint32_t sy0, sy1;
        bool y_nearest = (dh >= sh);

        if (y_nearest) {
            sy0 = xv_nearest_index(dy, sh, dh);
            sy1 = sy0 + 1U;
        } else {
            /* Source pixels span dh units, destination pixels sh units.
             * Integer intersections retain exact halves on either edge. */
            y0 = (uint64_t)dy * sh;
            y1 = (uint64_t)(dy + 1U) * sh;
            sy0 = (uint32_t)(y0 / dh);
            sy1 = (uint32_t)(y1 / dh + (y1 % dh != 0));
        }

        for (uint32_t dx = 0; dx < dw; ++dx) {
            uint64_t x0 = 0, x1 = 0;
            uint32_t sx0, sx1;
            bool x_nearest = (dw >= sw);
            double pr = 0.0, pg = 0.0, pb = 0.0, pa = 0.0, wsum = 0.0;

            if (x_nearest) {
                sx0 = xv_nearest_index(dx, sw, dw);
                sx1 = sx0 + 1U;
            } else {
                x0 = (uint64_t)dx * sw;
                x1 = (uint64_t)(dx + 1U) * sw;
                sx0 = (uint32_t)(x0 / dw);
                sx1 = (uint32_t)(x1 / dw + (x1 % dw != 0));
            }

            for (uint32_t sy = sy0; sy < sy1; ++sy) {
                uint64_t top = (uint64_t)sy * dh, bottom = (uint64_t)(sy + 1U) * dh;
                double wy = y_nearest ? 1.0 : (double)((bottom < y1 ? bottom : y1) - (top > y0 ? top : y0));
                const uint8_t *row;
                if (wy <= 0.0) continue;
                row = src + (size_t)sy * sw * 4U;
                for (uint32_t sx = sx0; sx < sx1; ++sx) {
                    uint64_t left = (uint64_t)sx * dw, right = (uint64_t)(sx + 1U) * dw;
                    double wx = x_nearest ? 1.0 : (double)((right < x1 ? right : x1) - (left > x0 ? left : x0));
                    double w, a;
                    const uint8_t *p;
                    if (wx <= 0.0) continue;
                    w = wx * wy;
                    p = row + (size_t)sx * 4U;
                    a = p[3];
                    pr += w * p[0] * a;
                    pg += w * p[1] * a;
                    pb += w * p[2] * a;
                    pa += w * a;
                    wsum += w;
                }
            }

            {
                uint8_t *out = dst + ((size_t)dy * dw + dx) * 4U;
                uint8_t alpha = xv_clamp_u8(pa / wsum);
                if (!alpha) {
                    memset(out, 0, 4);
                } else {
                    out[0] = xv_clamp_u8(pr / pa);
                    out[1] = xv_clamp_u8(pg / pa);
                    out[2] = xv_clamp_u8(pb / pa);
                    out[3] = alpha;
                }
            }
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
    bool composed;
} xv_resized_frame;

static xx_image_status xv_keep_background(const xx_image *image, uint32_t width, uint32_t height,
                                          bool opaque_gif, xv_resized_frame **frames);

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

/* First destination centre whose selected source pixel is at/after edge. */
static uint32_t xv_nearest_edge(int64_t edge, uint32_t source, uint32_t target)
{
    if (edge <= 0) return 0;
    if ((uint64_t)edge >= source) return target;
    return (uint32_t)(((uint64_t)edge * target + (source - 1U) / 2U) / source);
}

static bool xv_opaque_gif(const xx_image *image)
{
    return strcmp(image->info.codec, "gif") == 0 && image->background && !xv_has_alpha(image);
}

static xx_image_status xv_empty_patch(xv_resized_frame *out, uint32_t screen_width, uint8_t alpha)
{
    out->width = out->height = 1;
    out->x = screen_width <= INT32_MAX ? (int32_t)screen_width : -1;
    out->y = 0;
    out->rgba = (uint8_t *)calloc(4, 1);
    if (!out->rgba) return XX_IMAGE_ERR_MEMORY;
    out->rgba[3] = alpha;
    return XX_IMAGE_OK;
}

static xx_image_status xv_nearest_patch(const xx_image_frame *frame, uint32_t old_w, uint32_t old_h,
                                       uint32_t new_w, uint32_t new_h, uint8_t empty_alpha, xv_resized_frame *out)
{
    uint32_t left = xv_nearest_edge(frame->x, old_w, new_w);
    uint32_t top = xv_nearest_edge(frame->y, old_h, new_h);
    uint32_t right = xv_nearest_edge((int64_t)frame->x + frame->width, old_w, new_w);
    uint32_t bottom = xv_nearest_edge((int64_t)frame->y + frame->height, old_h, new_h);
    size_t bytes;
    if (left == right || top == bottom) return xv_empty_patch(out, new_w, empty_alpha);
    if (!xv_rgba_bytes(frame->width, frame->height, &bytes)) return XX_IMAGE_ERR_ARGUMENT;
    out->x = (int32_t)left;
    out->y = (int32_t)top;
    out->width = right - left;
    out->height = bottom - top;
    if (!xv_rgba_bytes(out->width, out->height, &bytes)) return XX_IMAGE_ERR_MEMORY;
    out->rgba = (uint8_t *)malloc(bytes);
    if (!out->rgba) return XX_IMAGE_ERR_MEMORY;
    for (uint32_t y = top; y < bottom; ++y) {
        size_t sy = (size_t)((int64_t)xv_nearest_index(y, old_h, new_h) - frame->y);
        for (uint32_t x = left; x < right; ++x) {
            size_t sx = (size_t)((int64_t)xv_nearest_index(x, old_w, new_w) - frame->x);
            memcpy(out->rgba + ((size_t)(y - top) * out->width + x - left) * 4U,
                   frame->rgba + (sy * frame->width + sx) * 4U, 4U);
        }
    }
    return XX_IMAGE_OK;
}

static xx_image_status xv_build_resized(const xx_image *image, uint32_t new_w, uint32_t new_h,
                                        xxvis_resample method, bool opaque_gif, xv_resized_frame **out_frames)
{
    uint32_t old_w = image->width ? image->width : image->frames[0].width;
    uint32_t old_h = image->height ? image->height : image->frames[0].height;
    double sx, sy;
    xv_resized_frame *rf;
    bool nearest_animation = method == XXVIS_RESAMPLE_NEAREST && xxvis_is_animation(image);
    uint8_t empty_alpha = opaque_gif ? 255 : 0;

    if (!old_w || !old_h) return XX_IMAGE_ERR_ARGUMENT;
    sx = (double)new_w / (double)old_w;
    sy = (double)new_h / (double)old_h;

    rf = (xv_resized_frame *)calloc(image->frame_count, sizeof(*rf));
    if (!rf) return XX_IMAGE_ERR_MEMORY;

    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        if (nearest_animation) {
            xx_image_status st = xv_nearest_patch(f, old_w, old_h, new_w, new_h, empty_alpha, &rf[i]);
            if (st != XX_IMAGE_OK) {
                xv_free_resized(rf, image->frame_count);
                return st;
            }
            continue;
        }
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

    if (nearest_animation) {
        xx_image_status st = xv_keep_background(image, new_w, new_h, opaque_gif, &rf);
        if (st != XX_IMAGE_OK) {
            xv_free_resized(rf, image->frame_count);
            return st;
        }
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
        if (rf[i].composed) {
            f->dispose = 0;
            f->blend = 1;
        }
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
    out->composed = true;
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
        if (resized[i].composed) {
            frames[i].dispose = 0;
            frames[i].blend = 1;
        }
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

static bool xv_resized_has_alpha(const xx_image *image, const xv_resized_frame *frames)
{
    if (image->info.has_alpha) return true;
    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame frame = {0};
        frame.width = frames[i].width;
        frame.height = frames[i].height;
        frame.rgba = frames[i].rgba;
        if (xx_image_frame_has_alpha(&frame)) return true;
    }
    return false;
}

/* Sampling or cropping can remove the last alpha pixel from an edited GIF.
 * Preserve its transparent playback background without changing source metadata.
 * Replay only the target-sized patches; the original canvas may be huge. */
static xx_image_status xv_keep_background(const xx_image *image, uint32_t width, uint32_t height,
                                          bool opaque_gif, xv_resized_frame **frames)
{
    xx_image view;
    xv_resized_frame *composed = NULL;
    size_t bytes;
    xx_image_status st;
    if (strcmp(image->info.codec, "gif") != 0 || !image->background || image->info.has_alpha || opaque_gif) return XX_IMAGE_OK;
    if (xv_resized_has_alpha(image, *frames)) return XX_IMAGE_OK;
    if (!xv_rgba_bytes(width, height, &bytes)) return XX_IMAGE_ERR_MEMORY;
    view = *image;
    view.info.has_alpha = true;
    st = xv_build_padded_animation(&view, *frames, width, height, width, height, 0, 0, 0, bytes, &composed);
    if (st != XX_IMAGE_OK) return st;
    xv_free_resized(*frames, image->frame_count);
    *frames = composed;
    return XX_IMAGE_OK;
}

static xx_image_status xv_crop_patch(const xv_resized_frame *frame, uint32_t x, uint32_t y,
                                    uint32_t width, uint32_t height, bool animation, uint8_t empty_alpha,
                                    xv_resized_frame *out)
{
    int64_t l = frame->x > (int64_t)x ? frame->x : (int64_t)x;
    int64_t t = frame->y > (int64_t)y ? frame->y : (int64_t)y;
    int64_t r = (int64_t)frame->x + frame->width, b = (int64_t)frame->y + frame->height;
    size_t bytes;
    out->composed = frame->composed;
    if (r > (int64_t)x + width) r = (int64_t)x + width;
    if (b > (int64_t)y + height) b = (int64_t)y + height;
    if (r <= l || b <= t) {
        xx_image_status st = xv_empty_patch(out, width, animation ? empty_alpha : 0);
        if (!animation) out->x = 0;
        return st;
    }
    out->width = (uint32_t)(r - l); out->height = (uint32_t)(b - t);
    out->x = (int32_t)(l - x); out->y = (int32_t)(t - y);
    if (!xv_rgba_bytes(out->width, out->height, &bytes)) return XX_IMAGE_ERR_MEMORY;
    out->rgba = (uint8_t *)malloc(bytes);
    if (!out->rgba) return XX_IMAGE_ERR_MEMORY;
    for (int64_t row = t; row < b; ++row)
        memcpy(out->rgba + (size_t)(row - t) * out->width * 4,
               frame->rgba + ((size_t)(row - frame->y) * frame->width + (size_t)(l - frame->x)) * 4,
               (size_t)out->width * 4);
    return XX_IMAGE_OK;
}

xx_image_status xxvis_crop(xx_image *image, uint32_t x, uint32_t y, uint32_t width, uint32_t height)
{
    xv_resized_frame *cropped;
    uint32_t sw, sh;
    bool animation, opaque_gif;
    xx_image_status st = xv_validate_frames(image);
    if (st != XX_IMAGE_OK) return st;
    sw = image->width ? image->width : image->frames[0].width;
    sh = image->height ? image->height : image->frames[0].height;
    if (!width || !height || x >= sw || y >= sh || width > sw - x || height > sh - y) return XX_IMAGE_ERR_ARGUMENT;
    animation = xxvis_is_animation(image);
    opaque_gif = animation && xv_opaque_gif(image);
    cropped = (xv_resized_frame *)calloc(image->frame_count, sizeof(*cropped));
    if (!cropped) return XX_IMAGE_ERR_MEMORY;
    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        xv_resized_frame source = {f->rgba, f->width, f->height, f->x, f->y, false};
        st = xv_crop_patch(&source, x, y, width, height, animation, opaque_gif ? 255 : 0, &cropped[i]);
        if (st != XX_IMAGE_OK) { xv_free_resized(cropped, image->frame_count); return st; }
    }
    if (animation) {
        st = xv_keep_background(image, width, height, opaque_gif, &cropped);
        if (st != XX_IMAGE_OK) { xv_free_resized(cropped, image->frame_count); return st; }
    }
    xv_commit_resized(image, cropped, width, height);
    return XX_IMAGE_OK;
}

xx_image_status xxvis_resize(xx_image *image, uint32_t width, uint32_t height, xxvis_resample method)
{
    uint32_t old_w, old_h, new_w, new_h;
    xv_resized_frame *rf = NULL;
    xx_image_status st;
    bool opaque_gif;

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

    opaque_gif = method == XXVIS_RESAMPLE_NEAREST && xxvis_is_animation(image) && xv_opaque_gif(image);
    st = xv_build_resized(image, new_w, new_h, method, opaque_gif, &rf);
    if (st != XX_IMAGE_OK) return st;
    xv_commit_resized(image, rf, new_w, new_h);
    return XX_IMAGE_OK;
}

xx_image_status xxvis_contain(xx_image *image, uint32_t box_w, uint32_t box_h, uint32_t background, xxvis_resample method)
{
    uint32_t old_w, old_h, fit_w, fit_h, pad_x, pad_y;
    xv_resized_frame *rf = NULL;
    size_t box_bytes = 0;
    uint8_t bg[4];
    xx_image_status st;
    bool opaque_gif;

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

    opaque_gif = method == XXVIS_RESAMPLE_NEAREST && xxvis_is_animation(image) && xv_opaque_gif(image);
    st = xv_build_resized(image, fit_w, fit_h, method, opaque_gif, &rf);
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

    for (size_t i = 0; i < image->frame_count; ++i) {
        uint8_t *padded;
        if (rf[i].width == box_w && rf[i].height == box_h && rf[i].x == 0 && rf[i].y == 0 && !pad_x && !pad_y) continue;
        size_t total_px = (size_t)box_w * (size_t)box_h;
        padded = (uint8_t *)malloc(box_bytes);
        if (!padded) {
            xv_free_resized(rf, image->frame_count);
            return XX_IMAGE_ERR_MEMORY;
        }
        bg[0] = (uint8_t)(background >> 24);
        bg[1] = (uint8_t)(background >> 16);
        bg[2] = (uint8_t)(background >> 8);
        bg[3] = (uint8_t)background;
        if (background == 0) {
            memset(padded, 0, box_bytes);
        } else {
            for (size_t p = 0; p < total_px; ++p) memcpy(padded + p * 4U, bg, 4U);
        }

        {
            int64_t ox = (int64_t)pad_x + rf[i].x;
            int64_t oy = (int64_t)pad_y + rf[i].y;
            int64_t l = ox > 0 ? ox : 0;
            int64_t t = oy > 0 ? oy : 0;
            int64_t r = ox + (int64_t)rf[i].width;
            int64_t b = oy + (int64_t)rf[i].height;
            if (r > (int64_t)box_w) r = (int64_t)box_w;
            if (b > (int64_t)box_h) b = (int64_t)box_h;
            if (r > l && b > t) {
                for (int64_t row = t; row < b; ++row) {
                    memcpy(padded + ((size_t)row * box_w + (size_t)l) * 4U,
                           rf[i].rgba + ((size_t)(row - oy) * rf[i].width + (size_t)(l - ox)) * 4U,
                           (size_t)(r - l) * 4U);
                }
            }
        }

        free(rf[i].rgba);
        rf[i].rgba = padded;
        rf[i].width = box_w;
        rf[i].height = box_h;
        rf[i].x = 0;
        rf[i].y = 0;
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
    bool animation, nearest_animation, opaque_gif;
    uint8_t empty_alpha;

    st = xv_validate_frames(image);
    if (st != XX_IMAGE_OK) return st;
    if (!box_w || !box_h || box_w > 65535U || box_h > 65535U || (unsigned)method > (unsigned)XXVIS_RESAMPLE_BOX) {
        return XX_IMAGE_ERR_ARGUMENT;
    }

    old_w = image->width ? image->width : image->frames[0].width;
    old_h = image->height ? image->height : image->frames[0].height;
    if (!old_w || !old_h) return XX_IMAGE_ERR_ARGUMENT;
    animation = xxvis_is_animation(image);
    nearest_animation = method == XXVIS_RESAMPLE_NEAREST && animation;
    opaque_gif = animation && xv_opaque_gif(image);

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

    st = xv_build_resized(image, cov_w, cov_h, method, opaque_gif, &rf);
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

    if (animation && !nearest_animation && !opaque_gif && strcmp(image->info.codec, "gif") == 0 && image->background)
        opaque_gif = !xv_resized_has_alpha(image, rf);
    empty_alpha = opaque_gif ? 255 : 0;
    for (size_t i = 0; i < image->frame_count; ++i) {
        st = xv_crop_patch(&rf[i], crop_x, crop_y, box_w, box_h, animation, empty_alpha, &cropped[i]);
        if (st != XX_IMAGE_OK) {
            xv_free_resized(cropped, image->frame_count);
            xv_free_resized(rf, image->frame_count);
            return st;
        }
    }
    xv_free_resized(rf, image->frame_count);
    if (animation) {
        st = xv_keep_background(image, box_w, box_h, opaque_gif, &cropped);
        if (st != XX_IMAGE_OK) {
            xv_free_resized(cropped, image->frame_count);
            return st;
        }
    }
    xv_commit_resized(image, cropped, box_w, box_h);
    return XX_IMAGE_OK;
}
