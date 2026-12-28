/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis: display helpers on top of xxfclib's image model (xx_image.h).
 */

#include "xxvis_internal.h"
#include "xxfclib/formats/image/xx_image_codec.h"

#include <stdlib.h>
#include <string.h>

const char *xxvis_version(void)
{
    return XXVIS_VERSION_STRING;
}

/* Logical screen size: image->width x height, else the size of frame 0. */
static void xv_screen(const xx_image *img, uint32_t *w, uint32_t *h)
{
    *w = img->width ? img->width : img->frames[0].width;
    *h = img->height ? img->height : img->frames[0].height;
}

bool xxvis_is_animation(const xx_image *img)
{
    const xx_image_frame *f;
    uint32_t w, h;
    if (!img || !img->frame_count || !img->frames) return false;
    /* Set by the animation codecs (GIF, APNG, WebP, FLIC, ANI, Aseprite,
     * animated Xcursor, ...); never by still multi-image files (icon sizes,
     * TIFF / DCX / MIFF pages, mipmaps, layers). */
    if (img->info.is_animated) return true;
    if (img->frame_count != 1) return false;
    /* one frame placed on a larger logical screen (a one-frame GIF / APNG) */
    f = &img->frames[0];
    xv_screen(img, &w, &h);
    return f->x || f->y || f->width != w || f->height != h;
}

/* A copy of frame @p frame as stored, w * h * 4 bytes. */
static uint8_t *xv_copy_frame(const xx_image_frame *f)
{
    uint8_t *copy;
    size_t bytes;
    if (!f->rgba || !f->width || !f->height || (uint64_t)f->width * f->height > SIZE_MAX / 4) return NULL;
    bytes = (size_t)f->width * f->height * 4;
    copy = (uint8_t *)malloc(bytes);
    if (copy) memcpy(copy, f->rgba, bytes);
    return copy;
}

bool xv_has_alpha(const xx_image *image)
{
    /* Keep source transparency keys, and account for alpha added by pixel edits. */
    if (image->info.has_alpha) return true;
    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        if (!f->rgba || !f->width || !f->height || (uint64_t)f->width * f->height > SIZE_MAX / 4) continue;
        if (xx_image_frame_has_alpha(f)) return true;
    }
    return false;
}

/* Replays frames 0..frame of an animation onto the logical screen. */
static uint8_t *xv_compose_animation(const xx_image *img, size_t frame, xv_composed_frame_fn callback, void *user)
{
    uint8_t *canvas;
    uint8_t *prev = NULL;
    uint32_t w, h;
    uint8_t background[4] = {0, 0, 0, 0};
    size_t bytes;
    xv_screen(img, &w, &h);
    if (!w || !h || (uint64_t)w * h > SIZE_MAX / 4) return NULL;
    bytes = (size_t)w * h * 4;
    canvas = (uint8_t *)calloc(1, bytes);
    if (!canvas) return NULL;
    if (strcmp(img->info.codec, "gif") == 0 && img->background && !xv_has_alpha(img)) {
        background[0] = (uint8_t)(img->background >> 24);
        background[1] = (uint8_t)(img->background >> 16);
        background[2] = (uint8_t)(img->background >> 8);
        background[3] = (uint8_t)img->background;
        for (size_t i = 0; i < bytes; i += 4) memcpy(canvas + i, background, 4);
    }
    /* Replay frames 0..frame with GIF/APNG disposal: 2 = restore background
     * (transparent), 3 = restore previous.  blend 1 replaces the pixels: the
     * codecs whose frames are each the whole picture (WebP, FLIC, ANI, ...)
     * set it, so those frames come back unchanged. */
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
        if (callback && !callback(canvas, w, h, k, user)) {
            free(prev);
            free(canvas);
            return NULL;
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

bool xv_for_each_composed_frame(const xx_image *image, xv_composed_frame_fn callback, void *user)
{
    uint8_t *canvas;
    if (!image || !image->frame_count || !image->frames || !callback) return false;
    canvas = xv_compose_animation(image, image->frame_count - 1, callback, user);
    if (!canvas) return false;
    free(canvas);
    return true;
}

uint8_t *xxvis_frame_pixels(const xx_image *img, size_t frame, uint32_t *width, uint32_t *height)
{
    uint8_t *rgba;
    uint32_t w, h;
    if (!img || frame >= img->frame_count || !img->frames || !width || !height) return NULL;
    if (xxvis_is_animation(img)) {
        xv_screen(img, &w, &h);
        rgba = xv_compose_animation(img, frame, NULL, NULL);
    } else {
        /* still multi-image file: the requested frame, unchanged */
        w = img->frames[frame].width;
        h = img->frames[frame].height;
        rgba = xv_copy_frame(&img->frames[frame]);
    }
    if (rgba) {
        *width = w;
        *height = h;
    }
    return rgba;
}

uint8_t *xxvis_compose_frame(const xx_image *img, size_t frame)
{
    const xx_image_frame *f;
    uint8_t *canvas;
    uint32_t w, h;
    if (!img || frame >= img->frame_count || !img->frames) return NULL;
    if (xxvis_is_animation(img)) return xv_compose_animation(img, frame, NULL, NULL);
    f = &img->frames[frame];
    xv_screen(img, &w, &h);
    if (f->width == w && f->height == h && !f->x && !f->y) return xv_copy_frame(f);
    /* A still frame of another size (a smaller icon, a page of another size):
     * the frame alone, unblended, at its position on a transparent logical
     * screen, clipped.  xxvis_frame_pixels returns it at its own size. */
    if (!w || !h || (uint64_t)w * h > SIZE_MAX / 4 || !f->rgba) return NULL;
    canvas = (uint8_t *)calloc((size_t)w * h, 4);
    if (!canvas) return NULL;
    for (uint32_t y = 0; y < f->height; ++y) {
        int64_t cy = (int64_t)f->y + y;
        int64_t x0 = f->x, x1 = (int64_t)f->x + f->width;
        if (cy < 0 || cy >= h) continue;
        if (x0 < 0) x0 = 0;
        if (x1 > (int64_t)w) x1 = w;
        if (x1 <= x0) continue;
        memcpy(canvas + ((size_t)cy * w + (size_t)x0) * 4, f->rgba + ((size_t)y * f->width + (size_t)(x0 - f->x)) * 4, (size_t)(x1 - x0) * 4);
    }
    return canvas;
}

bool xxvis_scale_frame(const xx_image *img, size_t frame, uint8_t *dst, uint32_t dw, uint32_t dh)
{
    const xx_image_frame *f;
    if (!img || frame >= img->frame_count || !img->frames || !dst || !dw || !dh || (uint64_t)dw * dh > SIZE_MAX / 4) return false;
    f = &img->frames[frame];
    if (!f->rgba || !f->width || !f->height || (uint64_t)f->width * f->height > SIZE_MAX / 4) return false;
    xv_resample_box(f->rgba, f->width, f->height, dst, dw, dh);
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
    if (!img || !img->frame_count || !img->frames) return XX_IMAGE_ERR_ARGUMENT;
    if (k == XV_IDENTITY) return XX_IMAGE_OK;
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
