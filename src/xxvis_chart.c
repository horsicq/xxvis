/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * Colormaps and 2D charts (scatter, series, heatmap, hexbin) for xxvis.
 */

#include "xxvis/xxvis.h"
#include "xxvis_draw_internal.h"

#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XV_MAX_TICKS 12

static const uint32_t xv_default_colors[8] = {
    0x1F77B4FFu, /* blue */
    0xFF7F0EFFu, /* orange */
    0x2CA02CFFu, /* green */
    0xD62728FFu, /* red */
    0x9467BDFFu, /* purple */
    0x8C564BFFu, /* brown */
    0xE377C2FFu, /* pink */
    0x17BECFFFu  /* cyan */
};

static uint32_t xv_lerp_colormap(const uint8_t (*stops)[3], size_t count, double t)
{
    double pos, frac;
    size_t idx;
    uint8_t r, g, b;
    if (!(t > 0.0)) t = 0.0;
    else if (t >= 1.0) t = 1.0;
    pos = t * (double)(count - 1u);
    idx = (size_t)pos;
    if (idx >= count - 1u) {
        idx = count - 1u;
        r = stops[idx][0];
        g = stops[idx][1];
        b = stops[idx][2];
    } else {
        frac = pos - (double)idx;
        r = (uint8_t)llround((double)stops[idx][0] + ((double)stops[idx + 1u][0] - (double)stops[idx][0]) * frac);
        g = (uint8_t)llround((double)stops[idx][1] + ((double)stops[idx + 1u][1] - (double)stops[idx][1]) * frac);
        b = (uint8_t)llround((double)stops[idx][2] + ((double)stops[idx + 1u][2] - (double)stops[idx][2]) * frac);
    }
    return ((uint32_t)r << 24) | ((uint32_t)g << 16) | ((uint32_t)b << 8) | 0xFFu;
}

uint32_t xxvis_colormap_color(xxvis_colormap map, double t)
{
    static const uint8_t viridis_stops[17][3] = {
        {68, 1, 84},    {72, 20, 103},  {72, 40, 120},  {68, 57, 131},  {62, 73, 137}, {55, 90, 140},
        {49, 104, 142}, {43, 117, 142}, {38, 130, 142}, {33, 145, 140}, {31, 158, 137}, {38, 173, 129},
        {53, 183, 121}, {78, 195, 107}, {110, 206, 88}, {181, 222, 43}, {253, 231, 37}
    };
    static const uint8_t gray_stops[2][3] = {{0, 0, 0}, {255, 255, 255}};
    static const uint8_t heat_stops[4][3] = {{0, 0, 0}, {255, 0, 0}, {255, 255, 0}, {255, 255, 255}};
    static const uint8_t blue_red_stops[3][3] = {{0, 0, 255}, {255, 255, 255}, {255, 0, 0}};
    switch (map) {
    case XXVIS_COLORMAP_GRAY: return xv_lerp_colormap(gray_stops, 2, t);
    case XXVIS_COLORMAP_HEAT: return xv_lerp_colormap(heat_stops, 4, t);
    case XXVIS_COLORMAP_BLUE_RED: return xv_lerp_colormap(blue_red_stops, 3, t);
    case XXVIS_COLORMAP_VIRIDIS:
    default: return xv_lerp_colormap(viridis_stops, 17, t);
    }
}

void xxvis_chart_style_init(xxvis_chart_style *style)
{
    if (!style) return;
    memset(style, 0, sizeof(*style));
    style->width = 640;
    style->height = 480;
    style->background = 0xFFFFFFFFu;
    style->foreground = 0x000000FFu;
    style->grid_color = 0xDDDDDDFFu;
    style->grid = true;
    style->text_scale = 1;
    style->colormap = XXVIS_COLORMAP_VIRIDIS;
}

typedef struct xv_axis {
    double min;
    double max;
    double step;
    double ticks[XV_MAX_TICKS];
    char labels[XV_MAX_TICKS][32];
    size_t count;
    bool inverted;
} xv_axis;

static void xv_strip_fixed_zeros(char *buf)
{
    char *dot = strchr(buf, '.');
    if (dot) {
        char *end = dot + strlen(dot);
        while (end > dot + 1 && end[-1] == '0') --end;
        if (end == dot + 1) *dot = '\0';
        else *end = '\0';
    }
    if (strcmp(buf, "-0") == 0) {
        buf[0] = '0';
        buf[1] = '\0';
    }
}

static void xv_normalize_neg_zero(char *buf)
{
    if (strcmp(buf, "-0") == 0) {
        buf[0] = '0';
        buf[1] = '\0';
    }
}

static bool xv_labels_distinct(char (*labels)[32], size_t count)
{
    for (size_t i = 0; i < count; ++i)
        for (size_t j = i + 1; j < count; ++j)
            if (strcmp(labels[i], labels[j]) == 0) return false;
    return true;
}

static void xv_format_axis_labels(xv_axis *ax)
{
    double max_abs = fmax(fabs(ax->min), fabs(ax->max));
    bool use_fixed = (max_abs < 1e6) && (ax->step >= 1e-4 || ax->step == 0.0);
    if (ax->count == 0) return;
    if (use_fixed) {
        int d0 = 0;
        if (ax->step > 0.0 && (ax->step < 1.0 - 1e-9 || fabs(ax->min - round(ax->min)) > 1e-6)) {
            d0 = (int)ceil(-log10(ax->step) - 1e-9);
            if (d0 < 0) d0 = 0;
            if (d0 > 8) d0 = 8;
        }
        for (int d = d0; d <= 12; ++d) {
            for (size_t i = 0; i < ax->count; ++i) {
                double v = ax->ticks[i];
                if (fabs(v) < 1e-12 * (ax->step > 0.0 ? ax->step : 1.0)) v = 0.0;
                snprintf(ax->labels[i], sizeof(ax->labels[i]), "%.*f", d, v);
                xv_strip_fixed_zeros(ax->labels[i]);
            }
            if (ax->count == 1 || xv_labels_distinct(ax->labels, ax->count)) return;
        }
    }
    for (int p = 2; p <= 12; ++p) {
        for (size_t i = 0; i < ax->count; ++i) {
            double v = ax->ticks[i];
            if (fabs(v) < 1e-12 * (ax->step > 0.0 ? ax->step : 1.0)) v = 0.0;
            snprintf(ax->labels[i], sizeof(ax->labels[i]), "%.*g", p, v);
            xv_normalize_neg_zero(ax->labels[i]);
        }
        if (ax->count == 1 || xv_labels_distinct(ax->labels, ax->count)) return;
    }
}

static void xv_format_pair(double vmin, double vmax, char *min_buf, size_t min_cap, char *max_buf, size_t max_cap)
{
    double max_abs = fmax(fabs(vmin), fabs(vmax));
    /* Only small magnitudes use fixed-format heuristics. Bound their inputs
     * so speculative evaluation cannot overflow for large endpoints. */
    double span = fabs(fmin(1e6, fmax(-1e6, vmax)) - fmin(1e6, fmax(-1e6, vmin)));
    double a = vmin == 0.0 ? 0.0 : vmin;
    double b = vmax == 0.0 ? 0.0 : vmax;
    if (a == b) {
        snprintf(min_buf, min_cap, "%.3g", a);
        snprintf(max_buf, max_cap, "%.3g", b);
        return;
    }
    if (max_abs < 1e6 && span >= 1e-4) {
        int d0 = 0;
        if (span > 0.0 && (span < 1.0 - 1e-9 || fabs(a - round(a)) > 1e-6 || fabs(b - round(b)) > 1e-6)) {
            d0 = (int)ceil(-log10(span) - 1e-9) + 1;
            if (d0 < 0) d0 = 0;
            if (d0 > 8) d0 = 8;
        }
        for (int d = d0; d <= 12; ++d) {
            snprintf(min_buf, min_cap, "%.*f", d, a);
            snprintf(max_buf, max_cap, "%.*f", d, b);
            xv_strip_fixed_zeros(min_buf);
            xv_strip_fixed_zeros(max_buf);
            if (strcmp(min_buf, max_buf) != 0) return;
        }
    }
    for (int p = 3; p <= DBL_DECIMAL_DIG; ++p) {
        snprintf(min_buf, min_cap, "%.*g", p, a);
        snprintf(max_buf, max_cap, "%.*g", p, b);
        xv_normalize_neg_zero(min_buf);
        xv_normalize_neg_zero(max_buf);
        if (strcmp(min_buf, max_buf) != 0) return;
    }
}

static void xv_widen_range(double *dmin, double *dmax, bool has_data)
{
    double lo = *dmin, hi = *dmax;
    if (!has_data || !isfinite(lo) || !isfinite(hi)) {
        *dmin = 0.0;
        *dmax = 1.0;
        return;
    }
    if (lo > hi) {
        double t = lo;
        lo = hi;
        hi = t;
    }
    if (hi - lo <= 1e-12 * fmax(1.0, fmax(fabs(lo), fabs(hi)))) {
        double pad = (lo == 0.0) ? 1.0 : fabs(lo) * 0.1;
        if (!isfinite(lo - pad) || !isfinite(hi + pad)) pad = 1.0;
        lo -= pad;
        hi += pad;
    }
    *dmin = lo;
    *dmax = hi;
}

static void xv_axis_compute(double dmin, double dmax, bool has_data, bool clamp_to_data, bool inverted, xv_axis *ax)
{
    static const double mult[3] = {1.0, 2.0, 5.0};
    double span, best_step = 0.0, best_kmin = 0.0, best_kmax = 0.0;
    int e0, best_dist = 1000;
    bool found = false;
    memset(ax, 0, sizeof(*ax));
    ax->inverted = inverted;
    xv_widen_range(&dmin, &dmax, has_data);
    span = dmax - dmin;
    e0 = (int)floor(log10(span));
    for (int e = e0 - 2; e <= e0 + 1; ++e) {
        double pow10;
        if (e < -300 || e > 300) continue;
        pow10 = pow(10.0, (double)e);
        for (int m = 0; m < 3; ++m) {
            double step = mult[m] * pow10;
            double kmin_d, kmax_d;
            int nt, dist;
            if (!isfinite(step) || step <= 0.0) continue;
            if (clamp_to_data) {
                kmin_d = ceil(dmin / step - 1e-9);
                kmax_d = floor(dmax / step + 1e-9);
            } else {
                kmin_d = floor(dmin / step + 1e-9);
                kmax_d = ceil(dmax / step - 1e-9);
            }
            if (kmax_d < kmin_d || kmax_d - kmin_d + 1.0 > (double)XV_MAX_TICKS) continue;
            nt = (int)(kmax_d - kmin_d) + 1;
            if (nt < 4 || nt > 10) continue;
            dist = nt >= 6 ? nt - 6 : 6 - nt;
            if (!found || dist < best_dist) {
                found = true;
                best_dist = dist;
                best_step = step;
                best_kmin = kmin_d;
                best_kmax = kmax_d;
            }
        }
    }
    if (!found) {
        best_step = span / 5.0;
        ax->count = 6;
        for (size_t i = 0; i < 6; ++i) ax->ticks[i] = dmin + (double)i * best_step;
        ax->step = best_step;
        ax->min = dmin;
        ax->max = dmax;
    } else {
        size_t n = (size_t)(best_kmax - best_kmin) + 1u;
        if (n > XV_MAX_TICKS) n = XV_MAX_TICKS;
        ax->count = n;
        ax->step = best_step;
        for (size_t i = 0; i < n; ++i) {
            double v = (best_kmin + (double)i) * best_step;
            if (fabs(v) < 1e-12 * best_step) v = 0.0;
            ax->ticks[i] = v;
        }
        if (clamp_to_data) {
            ax->min = dmin;
            ax->max = dmax;
        } else {
            ax->min = ax->ticks[0];
            ax->max = ax->ticks[n - 1u];
        }
    }
    xv_format_axis_labels(ax);
}

static int32_t xv_map_x(const xv_axis *ax, const xv_rect *plot, double v)
{
    double t = (ax->max > ax->min) ? (v - ax->min) / (ax->max - ax->min) : 0.5;
    double span = (double)(plot->w > 1 ? plot->w - 1 : 0);
    return plot->x + (int32_t)llround(t * span);
}

static int32_t xv_map_y(const xv_axis *ax, const xv_rect *plot, double v)
{
    double t = (ax->max > ax->min) ? (v - ax->min) / (ax->max - ax->min) : 0.5;
    double span = (double)(plot->h > 1 ? plot->h - 1 : 0);
    if (ax->inverted) return plot->y + (int32_t)llround(t * span);
    return plot->y + (plot->h - 1) - (int32_t)llround(t * span);
}

static xx_image_status xv_chart_validate(xx_image *out, const xxvis_chart_style *style)
{
    if (!out || !style) return XX_IMAGE_ERR_ARGUMENT;
    if (style->width < 64 || style->height < 64 || style->width > 8192 || style->height > 8192) return XX_IMAGE_ERR_ARGUMENT;
    if (style->text_scale > 16) return XX_IMAGE_ERR_ARGUMENT;
    return XX_IMAGE_OK;
}

typedef struct xv_chart_layout {
    uint32_t scale;
    xv_rect plot;
    xv_rect cb;
    bool has_colorbar;
    char cb_min[32];
    char cb_max[32];
} xv_chart_layout;

static void xv_fill_background(xx_image_frame *f, uint32_t rgba)
{
    size_t total = (size_t)f->width * f->height;
    uint8_t r = (uint8_t)(rgba >> 24), g = (uint8_t)(rgba >> 16), b = (uint8_t)(rgba >> 8), a = (uint8_t)(rgba & 0xFFu);
    uint8_t *p = f->rgba;
    for (size_t i = 0; i < total; ++i, p += 4) {
        p[0] = r;
        p[1] = g;
        p[2] = b;
        p[3] = a;
    }
}

static xx_image_status xv_chart_begin(xx_image *out, const xxvis_chart_style *style, const xv_axis *x_ax, const xv_axis *y_ax, bool has_colorbar,
                                      double cb_vmin, double cb_vmax, xv_chart_layout *lay)
{
    xx_image_status st;
    uint32_t s, tw = 0, th = 0, xw = 0, xh = 0, yw = 0, yh = 0, max_yw = 0, first_xw = 0, last_xw = 0, max_cbw = 0;
    int32_t W, H, pad, gap, tick_len, char_h, cb_w, cb_gap, cb_txt_gap;
    int32_t ml, mr, mt, mb, pw, ph;
    xx_image_frame *f;
    st = xx_image_create(out, style->width, style->height);
    if (st != XX_IMAGE_OK) return st;
    out->info.has_alpha = true;
    f = &out->frames[0];
    xv_fill_background(f, style->background);

    memset(lay, 0, sizeof(*lay));
    s = style->text_scale ? style->text_scale : 1u;
    lay->scale = s;
    lay->has_colorbar = has_colorbar;

    W = (int32_t)style->width;
    H = (int32_t)style->height;
    char_h = (int32_t)(8u * s);
    pad = (int32_t)(6u * s);
    gap = (int32_t)(4u * s);
    tick_len = 4;
    if (W < 128 || H < 128) {
        pad = 3;
        gap = 2;
        tick_len = 3;
    }

    if (style->title && style->title[0]) xxvis_text_size(style->title, s, &tw, &th);
    if (style->x_label && style->x_label[0]) xxvis_text_size(style->x_label, s, &xw, &xh);
    if (style->y_label && style->y_label[0]) xxvis_text_size(style->y_label, s, &yw, &yh);
    for (size_t i = 0; i < y_ax->count; ++i) {
        uint32_t w = 0;
        xxvis_text_size(y_ax->labels[i], s, &w, NULL);
        if (w > max_yw) max_yw = w;
    }
    if (x_ax->count > 0) {
        xxvis_text_size(x_ax->labels[0], s, &first_xw, NULL);
        xxvis_text_size(x_ax->labels[x_ax->count - 1u], s, &last_xw, NULL);
    }

    ml = pad + (int32_t)max_yw + gap + tick_len + 1;
    if (ml < pad + (int32_t)(first_xw / 2u) + 1) ml = pad + (int32_t)(first_xw / 2u) + 1;

    cb_w = (int32_t)(12u * s);
    if (W < 160) cb_w = 8;
    cb_gap = (int32_t)(8u * s);
    cb_txt_gap = (int32_t)(4u * s);
    if (W < 160) {
        cb_gap = 4;
        cb_txt_gap = 2;
    }
    if (has_colorbar) {
        uint32_t w0 = 0, w1 = 0;
        xv_format_pair(cb_vmin, cb_vmax, lay->cb_min, sizeof(lay->cb_min), lay->cb_max, sizeof(lay->cb_max));
        xxvis_text_size(lay->cb_min, s, &w0, NULL);
        xxvis_text_size(lay->cb_max, s, &w1, NULL);
        max_cbw = w0 > w1 ? w0 : w1;
        mr = cb_gap + cb_w + cb_txt_gap + (int32_t)max_cbw + pad + 1;
    } else {
        mr = pad + (int32_t)(last_xw / 2u) + 2;
    }

    mt = pad;
    if (th > 0) mt += (int32_t)th + gap;
    if (yh > 0) mt += (int32_t)yh + gap + char_h / 2;
    if (mt < pad + char_h / 2 + 1) mt = pad + char_h / 2 + 1;

    mb = pad + tick_len + gap + char_h + 1;
    if (xh > 0) mb += gap + (int32_t)xh;

    if (ml + mr >= W - 8) {
        int32_t avail = W - 8;
        int32_t sum = ml + mr;
        if (sum > 0) {
            ml = (int32_t)((int64_t)ml * avail / sum);
            mr = avail - ml;
        }
    }
    if (mt + mb >= H - 8) {
        int32_t avail = H - 8;
        int32_t sum = mt + mb;
        if (sum > 0) {
            mt = (int32_t)((int64_t)mt * avail / sum);
            mb = avail - mt;
        }
    }

    pw = W - ml - mr;
    ph = H - mt - mb;
    if (pw < 1) pw = 1;
    if (ph < 1) ph = 1;
    lay->plot.x = ml;
    lay->plot.y = mt;
    lay->plot.w = pw;
    lay->plot.h = ph;

    if (has_colorbar) {
        int32_t cbx = lay->plot.x + lay->plot.w + cb_gap;
        if (cbx + cb_w >= W - 2) cb_w = (W - 2) - cbx;
        if (cb_w < 2) cb_w = 2;
        lay->cb.x = cbx;
        lay->cb.y = lay->plot.y;
        lay->cb.w = cb_w;
        lay->cb.h = lay->plot.h;
    }

    if (style->grid) {
        for (size_t i = 0; i < x_ax->count; ++i) {
            int32_t tx = xv_map_x(x_ax, &lay->plot, x_ax->ticks[i]);
            xv_draw_line(f, &lay->plot, tx, lay->plot.y, tx, lay->plot.y + lay->plot.h - 1, style->grid_color, 1);
        }
        for (size_t i = 0; i < y_ax->count; ++i) {
            int32_t ty = xv_map_y(y_ax, &lay->plot, y_ax->ticks[i]);
            xv_draw_line(f, &lay->plot, lay->plot.x, ty, lay->plot.x + lay->plot.w - 1, ty, style->grid_color, 1);
        }
    }
    return XX_IMAGE_OK;
}

static void xv_chart_finish(xx_image *out, const xxvis_chart_style *style, const xv_axis *x_ax, const xv_axis *y_ax, const xv_chart_layout *lay)
{
    xx_image_frame *f = &out->frames[0];
    uint32_t s = lay->scale;
    int32_t W = (int32_t)f->width, H = (int32_t)f->height;
    int32_t pad = (W < 128 || H < 128) ? 3 : (int32_t)(6u * s);
    int32_t gap = (W < 128 || H < 128) ? 2 : (int32_t)(4u * s);
    int32_t tick_len = (W < 128 || H < 128) ? 3 : 4;
    int32_t char_h = (int32_t)(8u * s);
    int32_t px0 = lay->plot.x, py0 = lay->plot.y, px1 = lay->plot.x + lay->plot.w, py1 = lay->plot.y + lay->plot.h;
    int32_t bx0 = px0 - 1, by0 = py0 - 1, bx1 = px1, by1 = py1;
    int32_t cb_txt_gap = (W < 160) ? 2 : (int32_t)(4u * s);

    /* Plot frame */
    xv_draw_line(f, NULL, bx0, by0, bx1, by0, style->foreground, 1);
    xv_draw_line(f, NULL, bx0, by1, bx1, by1, style->foreground, 1);
    xv_draw_line(f, NULL, bx0, by0, bx0, by1, style->foreground, 1);
    xv_draw_line(f, NULL, bx1, by0, bx1, by1, style->foreground, 1);

    /* X ticks and labels */
    for (size_t i = 0; i < x_ax->count; ++i) {
        int32_t tx = xv_map_x(x_ax, &lay->plot, x_ax->ticks[i]);
        uint32_t lw = 0;
        int32_t lx;
        xv_draw_line(f, NULL, tx, by1 + 1, tx, by1 + tick_len, style->foreground, 1);
        xxvis_text_size(x_ax->labels[i], s, &lw, NULL);
        lx = tx - (int32_t)(lw / 2u);
        if (lx < 1) lx = 1;
        if (lx + (int32_t)lw > W - 1) lx = W - 1 - (int32_t)lw;
        xxvis_draw_text(out, lx, by1 + tick_len + gap, x_ax->labels[i], style->foreground, s);
    }

    /* Y ticks and labels */
    for (size_t i = 0; i < y_ax->count; ++i) {
        int32_t ty = xv_map_y(y_ax, &lay->plot, y_ax->ticks[i]);
        uint32_t lw = 0, lh = 0;
        int32_t lx, ly;
        xv_draw_line(f, NULL, bx0 - tick_len, ty, bx0 - 1, ty, style->foreground, 1);
        xxvis_text_size(y_ax->labels[i], s, &lw, &lh);
        lx = bx0 - tick_len - gap - (int32_t)lw;
        if (lx < 1) lx = 1;
        ly = ty - (int32_t)(lh / 2u);
        if (ly < 1) ly = 1;
        if (ly + (int32_t)lh > H - 1) ly = H - 1 - (int32_t)lh;
        xxvis_draw_text(out, lx, ly, y_ax->labels[i], style->foreground, s);
    }

    /* Title centred at top */
    if (style->title && style->title[0]) {
        uint32_t tw = 0;
        xxvis_text_size(style->title, s, &tw, NULL);
        xxvis_draw_text(out, (W - (int32_t)tw) / 2, pad, style->title, style->foreground, s);
    }

    /* Y label horizontally above the y axis */
    if (style->y_label && style->y_label[0]) {
        uint32_t yw = 0, yh = 0;
        int32_t yl_x, yl_y;
        xxvis_text_size(style->y_label, s, &yw, &yh);
        yl_x = bx0 - (int32_t)(yw / 2u);
        if (yl_x < pad) yl_x = pad;
        if (yl_x + (int32_t)yw > W - pad) yl_x = W - pad - (int32_t)yw;
        yl_y = by0 - gap - char_h / 2 - (int32_t)yh;
        if (yl_y < pad) yl_y = pad;
        xxvis_draw_text(out, yl_x, yl_y, style->y_label, style->foreground, s);
    }

    /* X label centred under the axis */
    if (style->x_label && style->x_label[0]) {
        uint32_t xw = 0;
        int32_t xl_x;
        int32_t xl_y = by1 + tick_len + gap + char_h + gap;
        xxvis_text_size(style->x_label, s, &xw, NULL);
        xl_x = px0 + (lay->plot.w - (int32_t)xw) / 2;
        if (xl_x < pad) xl_x = pad;
        if (xl_x + (int32_t)xw > W - pad) xl_x = W - pad - (int32_t)xw;
        xxvis_draw_text(out, xl_x, xl_y, style->x_label, style->foreground, s);
    }

    /* Colour bar */
    if (lay->has_colorbar && lay->cb.w > 0 && lay->cb.h > 0) {
        int32_t cx = lay->cb.x, cy = lay->cb.y, cw = lay->cb.w, ch = lay->cb.h;
        for (int32_t y = 0; y < ch; ++y) {
            double t = ch > 1 ? 1.0 - (double)y / (double)(ch - 1) : 1.0;
            uint32_t c = xxvis_colormap_color(style->colormap, t);
            xv_fill_rect(f, NULL, cx, cy + y, cw, 1, c);
        }
        xv_draw_line(f, NULL, cx - 1, cy - 1, cx + cw, cy - 1, style->foreground, 1);
        xv_draw_line(f, NULL, cx - 1, cy + ch, cx + cw, cy + ch, style->foreground, 1);
        xv_draw_line(f, NULL, cx - 1, cy - 1, cx - 1, cy + ch, style->foreground, 1);
        xv_draw_line(f, NULL, cx + cw, cy - 1, cx + cw, cy + ch, style->foreground, 1);
        xxvis_draw_text(out, cx + cw + cb_txt_gap, cy, lay->cb_max, style->foreground, s);
        xxvis_draw_text(out, cx + cw + cb_txt_gap, cy + ch - char_h, lay->cb_min, style->foreground, s);
    }
}

static uint32_t xv_pick_color(const xxvis_chart_style *style, size_t index)
{
    if (style->colors && style->color_count > 0) return style->colors[index % style->color_count];
    return xv_default_colors[index % 8u];
}

xx_image_status xxvis_chart_scatter(xx_image *out, const xxvis_chart_style *style, const double *x, const double *y, size_t count, uint32_t point_radius)
{
    xx_image_status st = xv_chart_validate(out, style);
    double xmin = 0.0, xmax = 0.0, ymin = 0.0, ymax = 0.0;
    bool has_data = false;
    xv_axis x_ax, y_ax;
    xv_chart_layout lay;
    uint32_t r;
    if (st != XX_IMAGE_OK) return st;
    if (count > 0 && (!x || !y)) return XX_IMAGE_ERR_ARGUMENT;

    for (size_t i = 0; i < count; ++i) {
        if (!isfinite(x[i]) || !isfinite(y[i])) continue;
        if (!has_data) {
            xmin = xmax = x[i];
            ymin = ymax = y[i];
            has_data = true;
        } else {
            if (x[i] < xmin) xmin = x[i];
            if (x[i] > xmax) xmax = x[i];
            if (y[i] < ymin) ymin = y[i];
            if (y[i] > ymax) ymax = y[i];
        }
    }
    xv_axis_compute(xmin, xmax, has_data, false, false, &x_ax);
    xv_axis_compute(ymin, ymax, has_data, false, false, &y_ax);
    st = xv_chart_begin(out, style, &x_ax, &y_ax, false, 0.0, 1.0, &lay);
    if (st != XX_IMAGE_OK) return st;

    r = point_radius ? point_radius : 2u;
    if (has_data) {
        xx_image_frame *f = &out->frames[0];
        for (size_t i = 0; i < count; ++i) {
            uint32_t col;
            if (!isfinite(x[i]) || !isfinite(y[i])) continue;
            col = xv_pick_color(style, i);
            xv_fill_disc(f, &lay.plot, xv_map_x(&x_ax, &lay.plot, x[i]), xv_map_y(&y_ax, &lay.plot, y[i]), r, col);
        }
    }
    xv_chart_finish(out, style, &x_ax, &y_ax, &lay);
    return XX_IMAGE_OK;
}

static void xv_draw_legend(xx_image *out, const xxvis_chart_style *style, const xv_chart_layout *lay, size_t series_count, const char *const *names)
{
    uint32_t s = lay->scale;
    int32_t pad = (int32_t)(4u * s);
    int32_t swatch_w = (int32_t)(12u * s);
    int32_t gap = (int32_t)(4u * s);
    int32_t row_h = (int32_t)(8u * s) + (int32_t)(3u * s);
    uint32_t max_nw = 0;
    size_t entries = 0;
    int32_t box_w, box_h, bx, by, cur_y;
    xx_image_frame *f = &out->frames[0];
    uint32_t bg;
    if (!names || !series_count) return;
    for (size_t k = 0; k < series_count; ++k) {
        if (names[k] && names[k][0]) {
            uint32_t nw = 0;
            xxvis_text_size(names[k], s, &nw, NULL);
            if (nw > max_nw) max_nw = nw;
            ++entries;
        }
    }
    if (!entries) return;
    box_w = pad * 2 + swatch_w + gap + (int32_t)max_nw;
    box_h = pad * 2 + (int32_t)entries * row_h - (int32_t)(3u * s);
    if (box_w + 4 > lay->plot.w || box_h + 4 > lay->plot.h) return;
    bx = lay->plot.x + lay->plot.w - box_w - (int32_t)(4u * s);
    by = lay->plot.y + (int32_t)(4u * s);
    bg = ((style->background & 0xFFu) == 0xFFu) ? ((style->background & 0xFFFFFF00u) | 0xE8u) : style->background;
    xv_fill_rect(f, &lay->plot, bx, by, box_w, box_h, bg);
    xv_draw_line(f, &lay->plot, bx, by, bx + box_w - 1, by, style->foreground, 1);
    xv_draw_line(f, &lay->plot, bx, by + box_h - 1, bx + box_w - 1, by + box_h - 1, style->foreground, 1);
    xv_draw_line(f, &lay->plot, bx, by, bx, by + box_h - 1, style->foreground, 1);
    xv_draw_line(f, &lay->plot, bx + box_w - 1, by, bx + box_w - 1, by + box_h - 1, style->foreground, 1);
    cur_y = by + pad;
    for (size_t k = 0; k < series_count; ++k) {
        if (names[k] && names[k][0]) {
            uint32_t col = xv_pick_color(style, k);
            int32_t mid_y = cur_y + (int32_t)(4u * s);
            xv_draw_line(f, &lay->plot, bx + pad, mid_y, bx + pad + swatch_w - 1, mid_y, col, 2);
            xxvis_draw_text(out, bx + pad + swatch_w + gap, cur_y, names[k], style->foreground, s);
            cur_y += row_h;
        }
    }
}

xx_image_status xxvis_chart_series(xx_image *out, const xxvis_chart_style *style, const double *x, const double *const *ys, size_t series_count, size_t count,
                                   const char *const *names)
{
    xx_image_status st = xv_chart_validate(out, style);
    double xmin = 0.0, xmax = 0.0, ymin = 0.0, ymax = 0.0;
    bool has_data = false;
    xv_axis x_ax, y_ax;
    xv_chart_layout lay;
    if (st != XX_IMAGE_OK) return st;
    if (series_count > 0 && !ys) return XX_IMAGE_ERR_ARGUMENT;
    if (count > 0) {
        for (size_t s = 0; s < series_count; ++s)
            if (!ys[s]) return XX_IMAGE_ERR_ARGUMENT;
    }

    for (size_t s = 0; s < series_count; ++s) {
        for (size_t i = 0; i < count; ++i) {
            double xv = x ? x[i] : (double)i;
            double yv = ys[s][i];
            if (!isfinite(xv) || !isfinite(yv)) continue;
            if (!has_data) {
                xmin = xmax = xv;
                ymin = ymax = yv;
                has_data = true;
            } else {
                if (xv < xmin) xmin = xv;
                if (xv > xmax) xmax = xv;
                if (yv < ymin) ymin = yv;
                if (yv > ymax) ymax = yv;
            }
        }
    }
    xv_axis_compute(xmin, xmax, has_data, false, false, &x_ax);
    xv_axis_compute(ymin, ymax, has_data, false, false, &y_ax);
    st = xv_chart_begin(out, style, &x_ax, &y_ax, false, 0.0, 1.0, &lay);
    if (st != XX_IMAGE_OK) return st;

    if (has_data) {
        xx_image_frame *f = &out->frames[0];
        for (size_t s = 0; s < series_count; ++s) {
            uint32_t col = xv_pick_color(style, s);
            bool have_prev = false, drew_seg = false;
            int32_t prev_x = 0, prev_y = 0;
            for (size_t i = 0; i < count; ++i) {
                double xv = x ? x[i] : (double)i;
                double yv = ys[s][i];
                int32_t px, py;
                if (!isfinite(xv) || !isfinite(yv)) {
                    if (have_prev && !drew_seg) xv_fill_disc(f, &lay.plot, prev_x, prev_y, 2, col);
                    have_prev = false;
                    drew_seg = false;
                    continue;
                }
                px = xv_map_x(&x_ax, &lay.plot, xv);
                py = xv_map_y(&y_ax, &lay.plot, yv);
                if (have_prev) {
                    xv_draw_line(f, &lay.plot, prev_x, prev_y, px, py, col, 2);
                    drew_seg = true;
                }
                prev_x = px;
                prev_y = py;
                have_prev = true;
            }
            if (have_prev && !drew_seg) xv_fill_disc(f, &lay.plot, prev_x, prev_y, 2, col);
        }
    }
    xv_chart_finish(out, style, &x_ax, &y_ax, &lay);
    xv_draw_legend(out, style, &lay, series_count, names);
    return XX_IMAGE_OK;
}

static double xv_heatmap_fraction(double value, double vmin, double vmax)
{
    if (vmin == vmax) return 0.5;
    if (value <= vmin) return 0.0;
    if (value >= vmax) return 1.0;
    /* A power-of-two scale preserves normal values exactly. Bound the
     * capacity calculation too, even if a compiler evaluates it eagerly.
     * Ordinary and subnormal spans retain their direct differences. */
    double factor = vmin < 0.0 && vmax > 0.0 && vmax >= DBL_MAX + fmin(vmin, 0.0) ? 0.5 : 1.0;
    value *= factor;
    vmin *= factor;
    vmax *= factor;
    return (value - vmin) / (vmax - vmin);
}

xx_image_status xxvis_chart_heatmap(xx_image *out, const xxvis_chart_style *style, const double *values, size_t columns, size_t rows)
{
    xx_image_status st = xv_chart_validate(out, style);
    double vmin = 0.0, vmax = 1.0;
    bool has_data = false;
    xv_axis x_ax, y_ax;
    xv_chart_layout lay;
    if (st != XX_IMAGE_OK) return st;
    if (columns > 0 && rows > SIZE_MAX / columns) return XX_IMAGE_ERR_ARGUMENT;
    if (columns > 0 && rows > 0 && !values) return XX_IMAGE_ERR_ARGUMENT;

    for (size_t i = 0; i < columns * rows; ++i) {
        if (!isfinite(values[i])) continue;
        if (!has_data) {
            vmin = vmax = values[i];
            has_data = true;
        } else {
            if (values[i] < vmin) vmin = values[i];
            if (values[i] > vmax) vmax = values[i];
        }
    }
    if (has_data) {
        xv_axis_compute(0.0, (double)columns, true, true, false, &x_ax);
        xv_axis_compute(0.0, (double)rows, true, true, true, &y_ax);
    } else {
        xv_axis_compute(0.0, 1.0, false, false, false, &x_ax);
        xv_axis_compute(0.0, 1.0, false, false, true, &y_ax);
    }

    st = xv_chart_begin(out, style, &x_ax, &y_ax, true, vmin, vmax, &lay);
    if (st != XX_IMAGE_OK) return st;

    if (has_data) {
        xx_image_frame *f = &out->frames[0];
        for (size_t r = 0; r < rows; ++r) {
            int32_t cy0 = lay.plot.y + (int32_t)((uint64_t)r * (uint64_t)lay.plot.h / rows);
            int32_t cy1 = lay.plot.y + (int32_t)((uint64_t)(r + 1u) * (uint64_t)lay.plot.h / rows);
            if (cy1 <= cy0) continue;
            for (size_t c = 0; c < columns; ++c) {
                double v = values[r * columns + c];
                int32_t cx0, cx1;
                double t;
                if (!isfinite(v)) continue;
                cx0 = lay.plot.x + (int32_t)((uint64_t)c * (uint64_t)lay.plot.w / columns);
                cx1 = lay.plot.x + (int32_t)((uint64_t)(c + 1u) * (uint64_t)lay.plot.w / columns);
                if (cx1 <= cx0) continue;
                t = xv_heatmap_fraction(v, vmin, vmax);
                xv_fill_rect(f, &lay.plot, cx0, cy0, cx1 - cx0, cy1 - cy0, xxvis_colormap_color(style->colormap, t));
            }
        }
    }
    xv_chart_finish(out, style, &x_ax, &y_ax, &lay);
    return XX_IMAGE_OK;
}

typedef struct xv_hex_bin {
    int32_t q;
    int32_t r;
    uint32_t count;
} xv_hex_bin;

static int xv_cmp_hex_bin(const void *a, const void *b)
{
    const xv_hex_bin *ha = (const xv_hex_bin *)a;
    const xv_hex_bin *hb = (const xv_hex_bin *)b;
    if (ha->r != hb->r) return ha->r < hb->r ? -1 : 1;
    if (ha->q != hb->q) return ha->q < hb->q ? -1 : 1;
    return 0;
}

static void xv_pixel_to_axial(double dx, double dy, double radius, int32_t *out_q, int32_t *out_r)
{
    static const double k_sqrt3_over_3 = 0.57735026918962576451;
    double qf = (k_sqrt3_over_3 * dx - (1.0 / 3.0) * dy) / radius;
    double rf = ((2.0 / 3.0) * dy) / radius;
    double sf = -qf - rf;
    int64_t qi = llround(qf), ri = llround(rf), si = llround(sf);
    double dq = fabs((double)qi - qf), dr = fabs((double)ri - rf), ds = fabs((double)si - sf);
    if (dq > dr && dq > ds) qi = -ri - si;
    else if (dr > ds) ri = -qi - si;
    *out_q = (int32_t)qi;
    *out_r = (int32_t)ri;
}

xx_image_status xxvis_chart_hexbin(xx_image *out, const xxvis_chart_style *style, const double *x, const double *y, size_t count, uint32_t hex_radius)
{
    static const double k_sqrt3 = 1.73205080756887729353;
    xx_image_status st = xv_chart_validate(out, style);
    double xmin = 0.0, xmax = 0.0, ymin = 0.0, ymax = 0.0;
    size_t valid_count = 0, unique_count = 0;
    xv_axis x_ax, y_ax;
    xv_chart_layout lay;
    xv_hex_bin *bins = NULL;
    uint32_t max_bin = 1u, hr;
    if (st != XX_IMAGE_OK) return st;
    if (count > 0 && (!x || !y)) return XX_IMAGE_ERR_ARGUMENT;

    for (size_t i = 0; i < count; ++i) {
        if (!isfinite(x[i]) || !isfinite(y[i])) continue;
        if (!valid_count) {
            xmin = xmax = x[i];
            ymin = ymax = y[i];
        } else {
            if (x[i] < xmin) xmin = x[i];
            if (x[i] > xmax) xmax = x[i];
            if (y[i] < ymin) ymin = y[i];
            if (y[i] > ymax) ymax = y[i];
        }
        ++valid_count;
    }

    xv_axis_compute(xmin, xmax, valid_count > 0, false, false, &x_ax);
    xv_axis_compute(ymin, ymax, valid_count > 0, false, false, &y_ax);

    if (valid_count > 0) {
        if (valid_count > SIZE_MAX / sizeof(*bins)) return XX_IMAGE_ERR_MEMORY;
        bins = (xv_hex_bin *)malloc(valid_count * sizeof(*bins));
        if (!bins) return XX_IMAGE_ERR_MEMORY;
    }

    /* Compute layout first to obtain plot dimensions, reserving colorbar label width. */
    hr = hex_radius ? hex_radius : 10u;
    {
        double cb_hint = valid_count > 0 ? (valid_count >= 1000000u ? 1234567.0 : (double)valid_count) : 1.0;
        st = xv_chart_begin(out, style, &x_ax, &y_ax, true, 0.0, cb_hint, &lay);
    }
    if (st != XX_IMAGE_OK) {
        free(bins);
        return st;
    }

    if (valid_count > 0) {
        double ox = (double)lay.plot.x + 0.5 * (double)lay.plot.w;
        double oy = (double)lay.plot.y + 0.5 * (double)lay.plot.h;
        size_t idx = 0;
        for (size_t i = 0; i < count; ++i) {
            int32_t px, py, q, r;
            if (!isfinite(x[i]) || !isfinite(y[i])) continue;
            px = xv_map_x(&x_ax, &lay.plot, x[i]);
            py = xv_map_y(&y_ax, &lay.plot, y[i]);
            xv_pixel_to_axial((double)px - ox, (double)py - oy, (double)hr, &q, &r);
            bins[idx].q = q;
            bins[idx].r = r;
            bins[idx].count = 1u;
            ++idx;
        }
        qsort(bins, valid_count, sizeof(*bins), xv_cmp_hex_bin);
        max_bin = 0u;
        for (size_t i = 0; i < valid_count;) {
            size_t j = i + 1u;
            while (j < valid_count && bins[j].q == bins[i].q && bins[j].r == bins[i].r) ++j;
            bins[unique_count] = bins[i];
            bins[unique_count].count = (uint32_t)(j - i);
            if (bins[unique_count].count > max_bin) max_bin = bins[unique_count].count;
            ++unique_count;
            i = j;
        }
        /* Refresh colorbar labels with actual max bin count. */
        xv_format_pair(0.0, (double)max_bin, lay.cb_min, sizeof(lay.cb_min), lay.cb_max, sizeof(lay.cb_max));
        {
            xx_image_frame *f = &out->frames[0];
            for (size_t i = 0; i < unique_count; ++i) {
                double cx_d = ox + (double)hr * k_sqrt3 * ((double)bins[i].q + 0.5 * (double)bins[i].r);
                double cy_d = oy + (double)hr * 1.5 * (double)bins[i].r;
                double t = (double)bins[i].count / (double)max_bin;
                xv_fill_hex_pointy(f, &lay.plot, (int32_t)llround(cx_d), (int32_t)llround(cy_d), hr, xxvis_colormap_color(style->colormap, t));
            }
        }
        free(bins);
    }

    xv_chart_finish(out, style, &x_ax, &y_ax, &lay);
    return XX_IMAGE_OK;
}
