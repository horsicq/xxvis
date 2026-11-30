/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * xxvis pixel adjustments, blur/sharpen, convolution, filters and dithering.
 */

#include "xxvis/xxvis.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

static bool xv_mul_size(size_t a, size_t b, size_t *out)
{
    if (a && b > SIZE_MAX / a) return false;
    *out = a * b;
    return true;
}

static bool xv_frame_pixels(const xx_image_frame *f, size_t *out_px)
{
    return xv_mul_size((size_t)f->width, (size_t)f->height, out_px);
}

static xx_image_status xv_check_image_frames(const xx_image *image, size_t *out_max_px)
{
    size_t max_px = 0;
    if (!image) return XX_IMAGE_ERR_ARGUMENT;
    if (!image->frame_count) {
        if (out_max_px) *out_max_px = 0;
        return XX_IMAGE_OK;
    }
    if (!image->frames) return XX_IMAGE_ERR_ARGUMENT;
    for (size_t i = 0; i < image->frame_count; ++i) {
        size_t px = 0;
        const xx_image_frame *f = &image->frames[i];
        if (!f->width || !f->height || !f->rgba || !xv_frame_pixels(f, &px)) return XX_IMAGE_ERR_ARGUMENT;
        if (px > max_px) max_px = px;
    }
    if (out_max_px) *out_max_px = max_px;
    return XX_IMAGE_OK;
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

static uint8_t **xv_alloc_frame_bufs(const xx_image *image)
{
    uint8_t **bufs = (uint8_t **)calloc(image->frame_count, sizeof(*bufs));
    if (!bufs) return NULL;
    for (size_t i = 0; i < image->frame_count; ++i) {
        size_t px = 0, bytes = 0;
        if (!xv_frame_pixels(&image->frames[i], &px) || !xv_mul_size(px, 4U, &bytes)) {
            for (size_t j = 0; j < i; ++j) free(bufs[j]);
            free(bufs);
            return NULL;
        }
        bufs[i] = (uint8_t *)malloc(bytes);
        if (!bufs[i]) {
            for (size_t j = 0; j < i; ++j) free(bufs[j]);
            free(bufs);
            return NULL;
        }
    }
    return bufs;
}

static void xv_free_frame_bufs(uint8_t **bufs, size_t count)
{
    if (!bufs) return;
    for (size_t i = 0; i < count; ++i) free(bufs[i]);
    free(bufs);
}

static void xv_commit_frame_bufs(xx_image *image, uint8_t **bufs)
{
    for (size_t i = 0; i < image->frame_count; ++i) {
        free(image->frames[i].rgba);
        image->frames[i].rgba = bufs[i];
    }
    free(bufs);
}

static int xv_clamp_coord(int64_t v, uint32_t limit)
{
    if (v < 0) return 0;
    if ((uint64_t)v >= (uint64_t)limit) return (int)(limit - 1U);
    return (int)v;
}

/* ---- simple per-pixel adjustments ------------------------------------------ */

xx_image_status xxvis_invert(xx_image *image)
{
    xx_image_status st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;

    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        uint8_t *p = f->rgba;
        for (size_t k = 0; k < px; ++k, p += 4) {
            p[0] = (uint8_t)(255U - p[0]);
            p[1] = (uint8_t)(255U - p[1]);
            p[2] = (uint8_t)(255U - p[2]);
        }
    }
    return XX_IMAGE_OK;
}

xx_image_status xxvis_brightness_contrast(xx_image *image, int brightness, int contrast)
{
    xx_image_status st;
    uint8_t lut[256];
    double b_off;

    if (!image || brightness < -100 || brightness > 100 || contrast < -100 || contrast > 100) return XX_IMAGE_ERR_ARGUMENT;
    st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;
    if (brightness == 0 && contrast == 0) return XX_IMAGE_OK;

    b_off = (double)brightness * 255.0 / 100.0;
    if (contrast == 100) {
        for (int v = 0; v < 256; ++v) {
            double base = (v < 128) ? 0.0 : 255.0;
            lut[v] = xv_clamp_u8(base + b_off);
        }
    } else {
        double f = (contrast > 0) ? (100.0 / (double)(100 - contrast)) : ((double)(100 + contrast) / 100.0);
        for (int v = 0; v < 256; ++v) {
            lut[v] = xv_clamp_u8(((double)v - 128.0) * f + 128.0 + b_off);
        }
    }

    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        uint8_t *p = f->rgba;
        for (size_t k = 0; k < px; ++k, p += 4) {
            p[0] = lut[p[0]];
            p[1] = lut[p[1]];
            p[2] = lut[p[2]];
        }
    }
    return XX_IMAGE_OK;
}

xx_image_status xxvis_opacity(xx_image *image, int percent)
{
    xx_image_status st;
    uint8_t lut[256];

    if (!image || percent < 0 || percent > 100) return XX_IMAGE_ERR_ARGUMENT;
    st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count || percent == 100) return st;

    for (int a = 0; a < 256; ++a) lut[a] = (uint8_t)((a * percent + 50) / 100);

    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        uint8_t *p = f->rgba;
        for (size_t k = 0; k < px; ++k, p += 4) p[3] = lut[p[3]];
    }
    return XX_IMAGE_OK;
}

static double xv_hue2rgb(double p, double q, double t)
{
    if (t < 0.0) t += 1.0;
    if (t > 1.0) t -= 1.0;
    if (t < 1.0 / 6.0) return p + (q - p) * 6.0 * t;
    if (t < 0.5) return q;
    if (t < 2.0 / 3.0) return p + (q - p) * (2.0 / 3.0 - t) * 6.0;
    return p;
}

xx_image_status xxvis_hsl(xx_image *image, int hue, int saturation, int lightness)
{
    xx_image_status st;

    if (!image || hue < -180 || hue > 180 || saturation < -100 || saturation > 100 || lightness < -100 || lightness > 100) {
        return XX_IMAGE_ERR_ARGUMENT;
    }
    st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;
    if (hue == 0 && saturation == 0 && lightness == 0) return XX_IMAGE_OK;

    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        uint8_t *p = f->rgba;
        for (size_t k = 0; k < px; ++k, p += 4) {
            double r = (double)p[0] / 255.0;
            double g = (double)p[1] / 255.0;
            double b = (double)p[2] / 255.0;
            double mx = r > g ? (r > b ? r : b) : (g > b ? g : b);
            double mn = r < g ? (r < b ? r : b) : (g < b ? g : b);
            double d = mx - mn;
            double l = 0.5 * (mx + mn);
            double h = 0.0, s = 0.0;

            if (d > 0.0) {
                double denom = (l <= 0.5) ? (mx + mn) : (2.0 - mx - mn);
                s = denom > 0.0 ? (d / denom) : 0.0;
                if (mx == r) h = 60.0 * ((g - b) / d + (g < b ? 6.0 : 0.0));
                else if (mx == g) h = 60.0 * ((b - r) / d + 2.0);
                else h = 60.0 * ((r - g) / d + 4.0);
            }

            if (hue != 0 && s > 0.0) {
                h = fmod(h + (double)hue, 360.0);
                if (h < 0.0) h += 360.0;
            }
            if (saturation < 0) s = s * (1.0 + (double)saturation / 100.0);
            else if (saturation > 0 && s > 0.0) s = s + (1.0 - s) * ((double)saturation / 100.0);

            if (lightness < 0) l = l * (1.0 + (double)lightness / 100.0);
            else if (lightness > 0) l = l + (1.0 - l) * ((double)lightness / 100.0);

            if (s < 0.0) s = 0.0;
            if (s > 1.0) s = 1.0;
            if (l < 0.0) l = 0.0;
            if (l > 1.0) l = 1.0;

            if (s <= 0.0) {
                r = g = b = l;
            } else {
                double q = (l < 0.5) ? (l * (1.0 + s)) : (l + s - l * s);
                double p_val = 2.0 * l - q;
                double hk = h / 360.0;
                r = xv_hue2rgb(p_val, q, hk + 1.0 / 3.0);
                g = xv_hue2rgb(p_val, q, hk);
                b = xv_hue2rgb(p_val, q, hk - 1.0 / 3.0);
            }
            p[0] = xv_clamp_u8(r * 255.0);
            p[1] = xv_clamp_u8(g * 255.0);
            p[2] = xv_clamp_u8(b * 255.0);
        }
    }
    return XX_IMAGE_OK;
}

/* ---- Gaussian blur & unsharp mask ------------------------------------------ */

static int xv_gaussian_kernel(double sigma, double *weights, int max_radius)
{
    int radius = (int)ceil(3.0 * sigma);
    double sum = 0.0;
    double inv2s2 = 1.0 / (2.0 * sigma * sigma);

    if (radius < 1) radius = 1;
    if (radius > max_radius) radius = max_radius;
    for (int k = -radius; k <= radius; ++k) {
        double w = exp(-(double)(k * k) * inv2s2);
        weights[k + radius] = w;
        sum += w;
    }
    for (int i = 0; i < 2 * radius + 1; ++i) weights[i] /= sum;
    return radius;
}

static void xv_blur_frame(const xx_image_frame *f, const double *weights, int radius, double *tmp, uint8_t *dst)
{
    uint32_t w = f->width, h = f->height;
    const uint8_t *src = f->rgba;

    for (uint32_t y = 0; y < h; ++y) {
        const uint8_t *srow = src + (size_t)y * w * 4U;
        double *trow = tmp + (size_t)y * w * 4U;
        for (uint32_t x = 0; x < w; ++x) {
            double s0 = 0.0, s1 = 0.0, s2 = 0.0, s3 = 0.0;
            for (int k = -radius; k <= radius; ++k) {
                int sx = xv_clamp_coord((int64_t)x + k, w);
                const uint8_t *p = srow + (size_t)sx * 4U;
                double a = (double)p[3] / 255.0;
                double wk = weights[k + radius];
                s0 += wk * (double)p[0] * a;
                s1 += wk * (double)p[1] * a;
                s2 += wk * (double)p[2] * a;
                s3 += wk * a;
            }
            trow[(size_t)x * 4U + 0U] = s0;
            trow[(size_t)x * 4U + 1U] = s1;
            trow[(size_t)x * 4U + 2U] = s2;
            trow[(size_t)x * 4U + 3U] = s3;
        }
    }

    for (uint32_t y = 0; y < h; ++y) {
        uint8_t *drow = dst + (size_t)y * w * 4U;
        for (uint32_t x = 0; x < w; ++x) {
            double s0 = 0.0, s1 = 0.0, s2 = 0.0, s3 = 0.0;
            uint8_t out_a;
            uint8_t *d = drow + (size_t)x * 4U;
            for (int k = -radius; k <= radius; ++k) {
                int sy = xv_clamp_coord((int64_t)y + k, h);
                const double *tp = tmp + ((size_t)sy * w + x) * 4U;
                double wk = weights[k + radius];
                s0 += wk * tp[0];
                s1 += wk * tp[1];
                s2 += wk * tp[2];
                s3 += wk * tp[3];
            }
            out_a = xv_clamp_u8(s3 * 255.0);
            if (out_a == 0 || s3 <= 0.0) {
                d[0] = 0;
                d[1] = 0;
                d[2] = 0;
                d[3] = 0;
            } else {
                d[0] = xv_clamp_u8(s0 / s3);
                d[1] = xv_clamp_u8(s1 / s3);
                d[2] = xv_clamp_u8(s2 / s3);
                d[3] = out_a;
            }
        }
    }
}

xx_image_status xxvis_blur(xx_image *image, double sigma)
{
    size_t max_px = 0, tmp_floats = 0, tmp_bytes = 0;
    xx_image_status st;
    double weights[601];
    int radius;
    uint8_t **bufs;
    double *tmp;

    if (!(sigma >= 0.0 && sigma <= 100.0)) return XX_IMAGE_ERR_ARGUMENT;
    st = xv_check_image_frames(image, &max_px);
    if (st != XX_IMAGE_OK || !image->frame_count || sigma == 0.0) return st;

    if (!xv_mul_size(max_px, 4U, &tmp_floats) || !xv_mul_size(tmp_floats, sizeof(double), &tmp_bytes)) {
        return XX_IMAGE_ERR_MEMORY;
    }

    bufs = xv_alloc_frame_bufs(image);
    if (!bufs) return XX_IMAGE_ERR_MEMORY;
    tmp = (double *)malloc(tmp_bytes);
    if (!tmp) {
        xv_free_frame_bufs(bufs, image->frame_count);
        return XX_IMAGE_ERR_MEMORY;
    }

    radius = xv_gaussian_kernel(sigma, weights, 300);
    for (size_t i = 0; i < image->frame_count; ++i) {
        xv_blur_frame(&image->frames[i], weights, radius, tmp, bufs[i]);
    }

    free(tmp);
    xv_commit_frame_bufs(image, bufs);
    return XX_IMAGE_OK;
}

xx_image_status xxvis_sharpen(xx_image *image, double sigma, int amount, int threshold)
{
    size_t max_px = 0, tmp_elems = 0, tmp_bytes = 0, blur_bytes = 0;
    xx_image_status st;
    double weights[601];
    int radius;
    uint8_t **bufs;
    double *tmp;
    uint8_t *blurred;
    double factor;

    if (!(sigma >= 0.0 && sigma <= 100.0) || amount < 0 || amount > 500 || threshold < 0 || threshold > 255) {
        return XX_IMAGE_ERR_ARGUMENT;
    }
    st = xv_check_image_frames(image, &max_px);
    if (st != XX_IMAGE_OK || !image->frame_count || amount == 0 || sigma == 0.0) return st;

    if (!xv_mul_size(max_px, 4U, &tmp_elems) || !xv_mul_size(tmp_elems, sizeof(double), &tmp_bytes) ||
        !xv_mul_size(tmp_elems, 1U, &blur_bytes)) {
        return XX_IMAGE_ERR_MEMORY;
    }

    bufs = xv_alloc_frame_bufs(image);
    if (!bufs) return XX_IMAGE_ERR_MEMORY;
    tmp = (double *)malloc(tmp_bytes);
    blurred = (uint8_t *)malloc(blur_bytes);
    if (!tmp || !blurred) {
        free(tmp);
        free(blurred);
        xv_free_frame_bufs(bufs, image->frame_count);
        return XX_IMAGE_ERR_MEMORY;
    }

    radius = xv_gaussian_kernel(sigma, weights, 300);
    factor = (double)amount / 100.0;

    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        const uint8_t *s = f->rgba;
        const uint8_t *b = blurred;
        uint8_t *d = bufs[i];

        xv_blur_frame(f, weights, radius, tmp, blurred);
        for (size_t k = 0; k < px; ++k, s += 4, b += 4, d += 4) {
            for (int c = 0; c < 3; ++c) {
                int diff = (int)s[c] - (int)b[c];
                if (diff > threshold || -diff > threshold) {
                    d[c] = xv_clamp_u8((double)s[c] + (double)diff * factor);
                } else {
                    d[c] = s[c];
                }
            }
            d[3] = s[3];
        }
    }

    free(tmp);
    free(blurred);
    xv_commit_frame_bufs(image, bufs);
    return XX_IMAGE_OK;
}

/* ---- normalise ------------------------------------------------------------- */

xx_image_status xxvis_normalise(xx_image *image)
{
    xx_image_status st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;

    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        uint8_t lo[3] = {255, 255, 255};
        uint8_t hi[3] = {0, 0, 0};
        bool any = false;
        const uint8_t *sp = f->rgba;
        uint8_t *dp = f->rgba;

        for (size_t k = 0; k < px; ++k, sp += 4) {
            if (sp[3] == 0) continue;
            any = true;
            for (int c = 0; c < 3; ++c) {
                if (sp[c] < lo[c]) lo[c] = sp[c];
                if (sp[c] > hi[c]) hi[c] = sp[c];
            }
        }
        if (!any) continue;

        {
            double scale[3];
            bool active[3];
            for (int c = 0; c < 3; ++c) {
                active[c] = hi[c] > lo[c];
                scale[c] = active[c] ? (255.0 / (double)(hi[c] - lo[c])) : 0.0;
            }
            if (!active[0] && !active[1] && !active[2]) continue;
            for (size_t k = 0; k < px; ++k, dp += 4) {
                if (dp[3] == 0) continue;
                for (int c = 0; c < 3; ++c) {
                    if (active[c]) dp[c] = xv_clamp_u8((double)(dp[c] - lo[c]) * scale[c]);
                }
            }
        }
    }
    return XX_IMAGE_OK;
}

/* ---- convolution & filters ------------------------------------------------- */

xx_image_status xxvis_convolve(xx_image *image, const float *kernel, int size, float divisor, float bias)
{
    xx_image_status st;
    int radius;
    double div;
    uint8_t **bufs;

    if (!image || !kernel || size < 1 || size > 15 || (size & 1) == 0) return XX_IMAGE_ERR_ARGUMENT;
    if (!(divisor == divisor) || !(bias == bias)) return XX_IMAGE_ERR_ARGUMENT;
    for (int i = 0; i < size * size; ++i) {
        if (!(kernel[i] == kernel[i])) return XX_IMAGE_ERR_ARGUMENT;
    }

    st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;

    div = (double)divisor;
    if (div == 0.0) {
        double sum = 0.0;
        for (int i = 0; i < size * size; ++i) sum += (double)kernel[i];
        div = (sum == 0.0) ? 1.0 : sum;
    }

    bufs = xv_alloc_frame_bufs(image);
    if (!bufs) return XX_IMAGE_ERR_MEMORY;

    radius = size / 2;
    for (size_t i = 0; i < image->frame_count; ++i) {
        const xx_image_frame *f = &image->frames[i];
        uint32_t w = f->width, h = f->height;
        const uint8_t *src = f->rgba;
        uint8_t *dst = bufs[i];

        for (uint32_t y = 0; y < h; ++y) {
            for (uint32_t x = 0; x < w; ++x) {
                double s0 = 0.0, s1 = 0.0, s2 = 0.0;
                uint8_t *d = dst + ((size_t)y * w + x) * 4U;
                const uint8_t *center = src + ((size_t)y * w + x) * 4U;
                for (int ky = -radius; ky <= radius; ++ky) {
                    int sy = xv_clamp_coord((int64_t)y + ky, h);
                    const uint8_t *srow = src + (size_t)sy * w * 4U;
                    const float *krow = kernel + (size_t)(ky + radius) * (size_t)size;
                    for (int kx = -radius; kx <= radius; ++kx) {
                        int sx = xv_clamp_coord((int64_t)x + kx, w);
                        const uint8_t *p = srow + (size_t)sx * 4U;
                        double kv = (double)krow[kx + radius];
                        s0 += kv * (double)p[0];
                        s1 += kv * (double)p[1];
                        s2 += kv * (double)p[2];
                    }
                }
                d[0] = xv_clamp_u8(s0 / div + (double)bias);
                d[1] = xv_clamp_u8(s1 / div + (double)bias);
                d[2] = xv_clamp_u8(s2 / div + (double)bias);
                d[3] = center[3];
            }
        }
    }

    xv_commit_frame_bufs(image, bufs);
    return XX_IMAGE_OK;
}

const char *xxvis_filter_name(xxvis_filter filter)
{
    static const char *const names[XXVIS_FILTER_COUNT] = {
        "grayscale", "sepia", "emboss", "edges", "smooth", "sharpen", "posterize", "solarize"
    };
    if ((unsigned)filter >= (unsigned)XXVIS_FILTER_COUNT) return "";
    return names[filter];
}

xx_image_status xxvis_apply_filter(xx_image *image, xxvis_filter filter)
{
    static const float emboss_k[9] = {-2.0f, -1.0f, 0.0f, -1.0f, 0.0f, 1.0f, 0.0f, 1.0f, 2.0f};
    static const float edges_k[9] = {-1.0f, -1.0f, -1.0f, -1.0f, 8.0f, -1.0f, -1.0f, -1.0f, -1.0f};
    static const float smooth_k[9] = {1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f};
    static const float sharpen_k[9] = {0.0f, -1.0f, 0.0f, -1.0f, 5.0f, -1.0f, 0.0f, -1.0f, 0.0f};
    xx_image_status st;

    if (!image || (unsigned)filter >= (unsigned)XXVIS_FILTER_COUNT) return XX_IMAGE_ERR_ARGUMENT;
    st = xv_check_image_frames(image, NULL);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;

    switch (filter) {
    case XXVIS_FILTER_EMBOSS: return xxvis_convolve(image, emboss_k, 3, 1.0f, 128.0f);
    case XXVIS_FILTER_EDGES: return xxvis_convolve(image, edges_k, 3, 1.0f, 0.0f);
    case XXVIS_FILTER_SMOOTH: return xxvis_convolve(image, smooth_k, 3, 9.0f, 0.0f);
    case XXVIS_FILTER_SHARPEN: return xxvis_convolve(image, sharpen_k, 3, 1.0f, 0.0f);
    default: break;
    }

    for (size_t i = 0; i < image->frame_count; ++i) {
        xx_image_frame *f = &image->frames[i];
        size_t px = (size_t)f->width * (size_t)f->height;
        uint8_t *p = f->rgba;
        for (size_t k = 0; k < px; ++k, p += 4) {
            if (filter == XXVIS_FILTER_GRAYSCALE) {
                uint8_t y = xv_clamp_u8(0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2]);
                p[0] = p[1] = p[2] = y;
            } else if (filter == XXVIS_FILTER_SEPIA) {
                double r = (double)p[0], g = (double)p[1], b = (double)p[2];
                p[0] = xv_clamp_u8(0.393 * r + 0.769 * g + 0.189 * b);
                p[1] = xv_clamp_u8(0.349 * r + 0.686 * g + 0.168 * b);
                p[2] = xv_clamp_u8(0.272 * r + 0.534 * g + 0.131 * b);
            } else if (filter == XXVIS_FILTER_POSTERIZE) {
                for (int c = 0; c < 3; ++c) {
                    int q = (int)round((double)p[c] * 3.0 / 255.0);
                    p[c] = (uint8_t)(q * 85);
                }
            } else if (filter == XXVIS_FILTER_SOLARIZE) {
                for (int c = 0; c < 3; ++c) {
                    if (p[c] > 128U) p[c] = (uint8_t)(255U - p[c]);
                }
            }
        }
    }
    return XX_IMAGE_OK;
}

/* ---- dithering ------------------------------------------------------------- */

static uint32_t xv_nearest_palette(const uint32_t *palette, uint32_t count, double r, double g, double b)
{
    uint32_t best = palette[0];
    double best_d2 = 1e30;
    for (uint32_t i = 0; i < count; ++i) {
        double pr = (double)(uint8_t)(palette[i] >> 24);
        double pg = (double)(uint8_t)(palette[i] >> 16);
        double pb = (double)(uint8_t)(palette[i] >> 8);
        double dr = r - pr, dg = g - pg, db = b - pb;
        double d2 = dr * dr + dg * dg + db * db;
        if (d2 < best_d2) {
            best_d2 = d2;
            best = palette[i];
        }
    }
    return best;
}

static double xv_palette_spacing(const uint32_t *palette, uint32_t count)
{
    double sum = 0.0;
    uint32_t used = 0;
    for (uint32_t i = 0; i < count; ++i) {
        uint8_t ri = (uint8_t)(palette[i] >> 24);
        uint8_t gi = (uint8_t)(palette[i] >> 16);
        uint8_t bi = (uint8_t)(palette[i] >> 8);
        int best_d2 = 0x7fffffff;
        int best_span = 0;
        for (uint32_t j = 0; j < count; ++j) {
            int dr, dg, db, d2, span, ar, ag, ab;
            if (i == j) continue;
            dr = (int)ri - (int)(uint8_t)(palette[j] >> 24);
            dg = (int)gi - (int)(uint8_t)(palette[j] >> 16);
            db = (int)bi - (int)(uint8_t)(palette[j] >> 8);
            d2 = dr * dr + dg * dg + db * db;
            if (d2 == 0) continue;
            ar = dr < 0 ? -dr : dr;
            ag = dg < 0 ? -dg : dg;
            ab = db < 0 ? -db : db;
            span = ar > ag ? (ar > ab ? ar : ab) : (ag > ab ? ag : ab);
            if (d2 < best_d2) {
                best_d2 = d2;
                best_span = span;
            }
        }
        if (best_span > 0) {
            sum += (double)best_span;
            ++used;
        }
    }
    return used ? (sum / (double)used) : 0.0;
}

static float xv_clamp_f255(float v)
{
    if (v < 0.0f) return 0.0f;
    if (v > 255.0f) return 255.0f;
    return v;
}

static void xv_diffuse_add(float *buf, uint32_t w, uint32_t h, int64_t x, int64_t y, float er, float eg, float eb, float weight)
{
    float *p;
    if (x < 0 || y < 0 || (uint64_t)x >= w || (uint64_t)y >= h) return;
    p = buf + ((size_t)y * w + (size_t)x) * 3U;
    p[0] += er * weight;
    p[1] += eg * weight;
    p[2] += eb * weight;
}

xx_image_status xxvis_dither(xx_image *image, const uint32_t *palette, uint32_t count, xxvis_dither_method method)
{
    static const uint32_t bw_palette[2] = {0x000000FFU, 0xFFFFFFFFU};
    static const uint8_t bayer4[4][4] = {
        {0, 8, 2, 10},
        {12, 4, 14, 6},
        {3, 11, 1, 9},
        {15, 7, 13, 5}
    };
    static const uint8_t bayer8[8][8] = {
        {0, 32, 8, 40, 2, 34, 10, 42},
        {48, 16, 56, 24, 50, 18, 58, 26},
        {12, 44, 4, 36, 14, 46, 6, 38},
        {60, 28, 52, 20, 62, 30, 54, 22},
        {3, 35, 11, 43, 1, 33, 9, 41},
        {51, 19, 59, 27, 49, 17, 57, 25},
        {15, 47, 7, 39, 13, 45, 5, 37},
        {63, 31, 55, 23, 61, 29, 53, 21}
    };
    size_t max_px = 0;
    xx_image_status st;
    const uint32_t *pal;
    uint32_t pal_count;

    if (!image || count < 2U || count > 256U || (unsigned)method > (unsigned)XXVIS_DITHER_BAYER8) {
        return XX_IMAGE_ERR_ARGUMENT;
    }
    st = xv_check_image_frames(image, &max_px);
    if (st != XX_IMAGE_OK || !image->frame_count) return st;

    if (palette) {
        pal = palette;
        pal_count = count;
    } else {
        pal = bw_palette;
        pal_count = 2U;
    }

    if (method == XXVIS_DITHER_NONE || method == XXVIS_DITHER_BAYER4 || method == XXVIS_DITHER_BAYER8) {
        double spread = (method == XXVIS_DITHER_NONE) ? 0.0 : xv_palette_spacing(pal, pal_count);
        for (size_t i = 0; i < image->frame_count; ++i) {
            xx_image_frame *f = &image->frames[i];
            uint32_t w = f->width, h = f->height;
            uint8_t *p = f->rgba;
            for (uint32_t y = 0; y < h; ++y) {
                for (uint32_t x = 0; x < w; ++x, p += 4) {
                    double bias = 0.0;
                    uint32_t chosen;
                    if (method == XXVIS_DITHER_BAYER4) {
                        bias = (((double)bayer4[y & 3U][x & 3U] + 0.5) / 16.0 - 0.5) * spread;
                    } else if (method == XXVIS_DITHER_BAYER8) {
                        bias = (((double)bayer8[y & 7U][x & 7U] + 0.5) / 64.0 - 0.5) * spread;
                    }
                    chosen = xv_nearest_palette(pal, pal_count, (double)p[0] + bias, (double)p[1] + bias, (double)p[2] + bias);
                    p[0] = (uint8_t)(chosen >> 24);
                    p[1] = (uint8_t)(chosen >> 16);
                    p[2] = (uint8_t)(chosen >> 8);
                }
            }
        }
        return XX_IMAGE_OK;
    }

    {
        size_t work_elems = 0, work_bytes = 0;
        uint8_t **bufs;
        float *work;

        if (!xv_mul_size(max_px, 3U, &work_elems) || !xv_mul_size(work_elems, sizeof(float), &work_bytes)) {
            return XX_IMAGE_ERR_MEMORY;
        }
        bufs = xv_alloc_frame_bufs(image);
        if (!bufs) return XX_IMAGE_ERR_MEMORY;
        work = (float *)malloc(work_bytes);
        if (!work) {
            xv_free_frame_bufs(bufs, image->frame_count);
            return XX_IMAGE_ERR_MEMORY;
        }

        for (size_t i = 0; i < image->frame_count; ++i) {
            const xx_image_frame *f = &image->frames[i];
            uint32_t w = f->width, h = f->height;
            size_t px = (size_t)w * (size_t)h;
            const uint8_t *src = f->rgba;
            uint8_t *dst = bufs[i];

            for (size_t k = 0; k < px; ++k) {
                work[k * 3U + 0U] = (float)src[k * 4U + 0U];
                work[k * 3U + 1U] = (float)src[k * 4U + 1U];
                work[k * 3U + 2U] = (float)src[k * 4U + 2U];
            }

            for (uint32_t y = 0; y < h; ++y) {
                for (uint32_t x = 0; x < w; ++x) {
                    size_t idx = (size_t)y * w + x;
                    float or_ = xv_clamp_f255(work[idx * 3U + 0U]);
                    float og = xv_clamp_f255(work[idx * 3U + 1U]);
                    float ob = xv_clamp_f255(work[idx * 3U + 2U]);
                    uint32_t chosen = xv_nearest_palette(pal, pal_count, (double)or_, (double)og, (double)ob);
                    uint8_t nr = (uint8_t)(chosen >> 24);
                    uint8_t ng = (uint8_t)(chosen >> 16);
                    uint8_t nb = (uint8_t)(chosen >> 8);
                    float er = or_ - (float)nr;
                    float eg = og - (float)ng;
                    float eb = ob - (float)nb;

                    dst[idx * 4U + 0U] = nr;
                    dst[idx * 4U + 1U] = ng;
                    dst[idx * 4U + 2U] = nb;
                    dst[idx * 4U + 3U] = src[idx * 4U + 3U];

                    if (method == XXVIS_DITHER_FLOYD_STEINBERG) {
                        xv_diffuse_add(work, w, h, (int64_t)x + 1, (int64_t)y, er, eg, eb, 7.0f / 16.0f);
                        xv_diffuse_add(work, w, h, (int64_t)x - 1, (int64_t)y + 1, er, eg, eb, 3.0f / 16.0f);
                        xv_diffuse_add(work, w, h, (int64_t)x, (int64_t)y + 1, er, eg, eb, 5.0f / 16.0f);
                        xv_diffuse_add(work, w, h, (int64_t)x + 1, (int64_t)y + 1, er, eg, eb, 1.0f / 16.0f);
                    } else {
                        const float k18 = 1.0f / 8.0f;
                        xv_diffuse_add(work, w, h, (int64_t)x + 1, (int64_t)y, er, eg, eb, k18);
                        xv_diffuse_add(work, w, h, (int64_t)x + 2, (int64_t)y, er, eg, eb, k18);
                        xv_diffuse_add(work, w, h, (int64_t)x - 1, (int64_t)y + 1, er, eg, eb, k18);
                        xv_diffuse_add(work, w, h, (int64_t)x, (int64_t)y + 1, er, eg, eb, k18);
                        xv_diffuse_add(work, w, h, (int64_t)x + 1, (int64_t)y + 1, er, eg, eb, k18);
                        xv_diffuse_add(work, w, h, (int64_t)x, (int64_t)y + 2, er, eg, eb, k18);
                    }
                }
            }
        }

        free(work);
        xv_commit_frame_bufs(image, bufs);
        return XX_IMAGE_OK;
    }
}
