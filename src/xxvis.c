/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis: display helpers on top of xxfclib's image model (xx_image.h).
 */

#include "xxvis/xxvis.h"

#include <stdlib.h>
#include <string.h>

const char *xxvis_version(void)
{
    return XXVIS_VERSION_STRING;
}

uint8_t *xxvis_compose_frame(const xx_image *img, size_t frame)
{
    uint8_t *canvas;
    uint8_t *prev = NULL;
    uint32_t w, h;
    uint8_t background[4] = {0, 0, 0, 0};
    size_t bytes;
    if (!img || frame >= img->frame_count) return NULL;
    w = img->width ? img->width : img->frames[0].width;
    h = img->height ? img->height : img->frames[0].height;
    if (!w || !h || (uint64_t)w * h > SIZE_MAX / 4) return NULL;
    bytes = (size_t)w * h * 4;
    canvas = (uint8_t *)calloc(1, bytes);
    if (!canvas) return NULL;
    if (strcmp(img->info.codec, "gif") == 0 && !img->info.has_alpha && img->background) {
        background[0] = (uint8_t)(img->background >> 24);
        background[1] = (uint8_t)(img->background >> 16);
        background[2] = (uint8_t)(img->background >> 8);
        background[3] = (uint8_t)img->background;
        for (size_t i = 0; i < bytes; i += 4) memcpy(canvas + i, background, 4);
    }
    /* Replay frames 0..frame with GIF/APNG disposal: 2 = restore background
     * (transparent), 3 = restore previous. */
    for (size_t k = 0; k <= frame; ++k) {
        const xx_image_frame *f = &img->frames[k];
        if (k < frame && f->dispose == 3) {
            if (!prev) {
                prev = (uint8_t *)malloc(bytes);
                if (!prev) {
                    free(canvas);
                    return NULL;
                }
            }
            memcpy(prev, canvas, bytes);
        }
        for (uint32_t y = 0; y < f->height; ++y) {
            int64_t cy = (int64_t)f->y + y;
            if (cy < 0 || cy >= h) continue;
            for (uint32_t x = 0; x < f->width; ++x) {
                int64_t cx = (int64_t)f->x + x;
                const uint8_t *s;
                uint8_t *d;
                if (cx < 0 || cx >= w) continue;
                s = f->rgba + ((size_t)y * f->width + x) * 4;
                d = canvas + ((size_t)cy * w + (size_t)cx) * 4;
                if (f->blend == 1 || s[3] == 255) memcpy(d, s, 4);
                else if (s[3]) {
                    unsigned a = s[3], ia = 255 - a, da = d[3];
                    unsigned oa = a * 255 + da * ia;
                    for (int c = 0; c < 3; ++c)
                        d[c] = (uint8_t)((s[c] * a * 255 + d[c] * da * ia + oa / 2) / oa);
                    d[3] = (uint8_t)((oa + 127) / 255);
                }
            }
        }
        if (k < frame && f->dispose == 2) {
            for (uint32_t y = 0; y < f->height; ++y) {
                int64_t cy = (int64_t)f->y + y;
                if (cy < 0 || cy >= h) continue;
                for (uint32_t x = 0; x < f->width; ++x) {
                    int64_t cx = (int64_t)f->x + x;
                    if (cx >= 0 && cx < w) memcpy(canvas + ((size_t)cy * w + (size_t)cx) * 4, background, 4);
                }
            }
        } else if (k < frame && f->dispose == 3) {
            memcpy(canvas, prev, bytes);
        }
    }
    free(prev);
    return canvas;
}

bool xxvis_scale_frame(const xx_image *img, size_t frame, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    const xx_image_frame *f;
    if (!img || frame >= img->frame_count || !dst || !dw || !dh) return false;
    f = &img->frames[frame];
    for (uint32_t y = 0; y < dh; ++y) {
        uint32_t y0 = (uint32_t)((uint64_t)y * f->height / dh), y1 = (uint32_t)((uint64_t)(y + 1) * f->height / dh);
        if (y1 <= y0) y1 = y0 + 1;
        for (uint32_t x = 0; x < dw; ++x) {
            uint32_t x0 = (uint32_t)((uint64_t)x * f->width / dw), x1 = (uint32_t)((uint64_t)(x + 1) * f->width / dw);
            uint64_t s[4] = {0, 0, 0, 0}, cnt = 0, wa = 0;
            if (x1 <= x0) x1 = x0 + 1;
            for (uint32_t sy = y0; sy < y1; ++sy)
                for (uint32_t sx = x0; sx < x1; ++sx) {
                    const uint8_t *p = f->rgba + ((size_t)sy * f->width + sx) * 4;
                    s[0] += (uint64_t)p[0] * p[3];
                    s[1] += (uint64_t)p[1] * p[3];
                    s[2] += (uint64_t)p[2] * p[3];
                    wa += p[3];
                    ++cnt;
                }
            {
                uint8_t *d = dst + ((size_t)y * dw + x) * 4;
                for (int c = 0; c < 3; ++c) d[c] = (uint8_t)(wa ? (s[c] + wa / 2) / wa : 0);
                d[3] = (uint8_t)((wa + cnt / 2) / cnt);
            }
        }
    }
    return true;
}


/* ---- in-place transforms ------------------------------------------------- */

/* The eight orientation-preserving and mirroring transforms of a W x H grid,
 * as a pixel map (px, py) -> (qx, qy). */
typedef enum xv_kind {
    XV_IDENTITY = 0,
    XV_ROT90,      /* clockwise */
    XV_ROT180,
    XV_ROT270,     /* counter-clockwise */
    XV_FLIP_H,
    XV_FLIP_V,
    XV_TRANSPOSE,  /* mirror across the main diagonal */
    XV_TRANSVERSE  /* mirror across the other diagonal */
} xv_kind;

static bool xv_swaps(xv_kind k)
{
    return k == XV_ROT90 || k == XV_ROT270 || k == XV_TRANSPOSE || k == XV_TRANSVERSE;
}

static void xv_map(xv_kind k, int64_t w, int64_t h, int64_t px, int64_t py, int64_t *qx, int64_t *qy)
{
    switch (k) {
    case XV_ROT90: *qx = h - 1 - py; *qy = px; break;
    case XV_ROT180: *qx = w - 1 - px; *qy = h - 1 - py; break;
    case XV_ROT270: *qx = py; *qy = w - 1 - px; break;
    case XV_FLIP_H: *qx = w - 1 - px; *qy = py; break;
    case XV_FLIP_V: *qx = px; *qy = h - 1 - py; break;
    case XV_TRANSPOSE: *qx = py; *qy = px; break;
    case XV_TRANSVERSE: *qx = h - 1 - py; *qy = w - 1 - px; break;
    default: *qx = px; *qy = py; break;
    }
}

static xx_image_status xv_transform(xx_image *img, xv_kind k)
{
    uint8_t **bufs;
    int64_t sw, sh;
    if (!img) return XX_IMAGE_ERR_ARGUMENT;
    if (k == XV_IDENTITY || !img->frame_count) return XX_IMAGE_OK;
    sw = img->width ? img->width : img->frames[0].width;
    sh = img->height ? img->height : img->frames[0].height;
    bufs = (uint8_t **)calloc(img->frame_count, sizeof(*bufs));
    if (!bufs) return XX_IMAGE_ERR_MEMORY;
    /* all new buffers first: a failure leaves the image unchanged */
    for (size_t i = 0; i < img->frame_count; ++i) {
        const xx_image_frame *f = &img->frames[i];
        int64_t fw = f->width, fh = f->height, nw = xv_swaps(k) ? fh : fw;
        bufs[i] = (uint8_t *)malloc((size_t)fw * (size_t)fh * 4);
        if (!bufs[i]) {
            for (size_t j = 0; j < i; ++j) free(bufs[j]);
            free(bufs);
            return XX_IMAGE_ERR_MEMORY;
        }
        for (int64_t v = 0; v < fh; ++v)
            for (int64_t u = 0; u < fw; ++u) {
                int64_t qx, qy;
                xv_map(k, fw, fh, u, v, &qx, &qy);
                memcpy(bufs[i] + ((size_t)qy * (size_t)nw + (size_t)qx) * 4, f->rgba + ((size_t)v * (size_t)fw + (size_t)u) * 4, 4);
            }
    }
    for (size_t i = 0; i < img->frame_count; ++i) {
        xx_image_frame *f = &img->frames[i];
        int64_t ax, ay, bx, by;
        /* the frame rectangle's corners on the logical screen */
        xv_map(k, sw, sh, f->x, f->y, &ax, &ay);
        xv_map(k, sw, sh, (int64_t)f->x + f->width - 1, (int64_t)f->y + f->height - 1, &bx, &by);
        free(f->rgba);
        f->rgba = bufs[i];
        if (xv_swaps(k)) {
            uint32_t t = f->width;
            f->width = f->height;
            f->height = t;
        }
        f->x = (int32_t)(ax < bx ? ax : bx);
        f->y = (int32_t)(ay < by ? ay : by);
    }
    free(bufs);
    if (xv_swaps(k)) {
        uint32_t t = img->width;
        double d = img->info.dpi_x;
        img->width = img->height;
        img->height = t;
        img->info.dpi_x = img->info.dpi_y;
        img->info.dpi_y = d;
    }
    return XX_IMAGE_OK;
}

xx_image_status xxvis_rotate(xx_image *image, int quarter_turns)
{
    static const xv_kind kinds[4] = {XV_IDENTITY, XV_ROT90, XV_ROT180, XV_ROT270};
    int n = quarter_turns % 4;
    if (n < 0) n += 4;
    return xv_transform(image, kinds[n]);
}

xx_image_status xxvis_flip(xx_image *image, bool horizontal)
{
    return xv_transform(image, horizontal ? XV_FLIP_H : XV_FLIP_V);
}

xx_image_status xxvis_apply_orientation(xx_image *image, int orientation)
{
    static const xv_kind kinds[9] = {XV_IDENTITY, XV_IDENTITY, XV_FLIP_H, XV_ROT180, XV_FLIP_V, XV_TRANSPOSE, XV_ROT90, XV_TRANSVERSE, XV_ROT270};
    if (orientation < 1 || orientation > 8) return XX_IMAGE_ERR_ARGUMENT;
    return xv_transform(image, kinds[orientation]);
}

xx_image_status xxvis_crop(xx_image *image, uint32_t x, uint32_t y, uint32_t width, uint32_t height)
{
    uint8_t **bufs;
    uint32_t sw, sh;
    if (!image || !image->frame_count || !width || !height) return XX_IMAGE_ERR_ARGUMENT;
    sw = image->width ? image->width : image->frames[0].width;
    sh = image->height ? image->height : image->frames[0].height;
    if (x >= sw || y >= sh || width > sw - x || height > sh - y) return XX_IMAGE_ERR_ARGUMENT;
    bufs = (uint8_t **)calloc(image->frame_count, sizeof(*bufs));
    if (!bufs) return XX_IMAGE_ERR_MEMORY;
    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        int64_t l = f->x > (int64_t)x ? f->x : (int64_t)x, t = f->y > (int64_t)y ? f->y : (int64_t)y;
        int64_t r = (int64_t)f->x + f->width, b = (int64_t)f->y + f->height;
        if (r > (int64_t)x + width) r = (int64_t)x + width;
        if (b > (int64_t)y + height) b = (int64_t)y + height;
        bufs[i] = (uint8_t *)calloc(r > l && b > t ? (size_t)(r - l) * (size_t)(b - t) : 1, 4);
        if (!bufs[i]) {
            for (size_t j = 0; j < i; ++j) free(bufs[j]);
            free(bufs);
            return XX_IMAGE_ERR_MEMORY;
        }
        if (r > l && b > t)
            for (int64_t row = t; row < b; ++row)
                memcpy(bufs[i] + (size_t)(row - t) * (size_t)(r - l) * 4, f->rgba + ((size_t)(row - f->y) * f->width + (size_t)(l - f->x)) * 4, (size_t)(r - l) * 4);
    }
    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        int64_t l = f->x > (int64_t)x ? f->x : (int64_t)x, t = f->y > (int64_t)y ? f->y : (int64_t)y;
        int64_t r = (int64_t)f->x + f->width, b = (int64_t)f->y + f->height;
        if (r > (int64_t)x + width) r = (int64_t)x + width;
        if (b > (int64_t)y + height) b = (int64_t)y + height;
        free(f->rgba);
        f->rgba = bufs[i];
        if (r > l && b > t) {
            f->width = (uint32_t)(r - l);
            f->height = (uint32_t)(b - t);
            f->x = (int32_t)(l - x);
            f->y = (int32_t)(t - y);
        } else {
            f->width = f->height = 1;
            f->x = f->y = 0;
        }
    }
    free(bufs);
    image->width = width;
    image->height = height;
    return XX_IMAGE_OK;
}

/* ---- conversion ------------------------------------------------------------ */

xx_image_status xxvis_convert_file(const char *in, const char *out, const xx_image_codec *codec, const xx_image_save_options *options)
{
    xx_image img;
    xx_image_status st;
    if (!in || !out) return XX_IMAGE_ERR_ARGUMENT;
    if (!codec) codec = xx_image_codec_for_path(out);
    if (!codec) return XX_IMAGE_ERR_FORMAT;
    if (!xx_image_codec_can_save(codec)) return XX_IMAGE_ERR_NO_ENCODER;
    st = xx_image_load_file(in, NULL, NULL, &img);
    if (st == XX_IMAGE_OK) st = xx_image_save_file(&img, out, codec, options);
    xx_image_free(&img);
    return st;
}
