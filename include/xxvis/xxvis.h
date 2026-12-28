/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 *
 * @file xxvis.h
 * @brief xxvis: display helpers for images loaded with xxfclib.
 *
 * The image model, the codec interface and every codec live in xxfclib:
 *
 *   xxfclib/formats/image/xx_image.h        xx_image, load / inspect / save, codec table
 *   xxfclib/formats/image/xx_image_codec.h  xx_image_codec interface and codec helpers
 *   xxfclib/formats/image/xx_image_props.h  header properties of every image format
 *
 * xxvis adds what a viewer needs on top: composing animation frames onto the
 * logical screen and scaling a frame for display.
 */

#ifndef XXVIS_H
#define XXVIS_H

#include "xxfclib/formats/image/xx_image.h"

#ifdef __cplusplus
extern "C" {
#endif

#define XXVIS_VERSION_MAJOR 0
#define XXVIS_VERSION_MINOR 2
#define XXVIS_VERSION_PATCH 0
#define XXVIS_VERSION_STRING "0.2.0"

const char *xxvis_version(void);

/** true when the frames are an animation to compose on the logical screen:
 *  image->info.is_animated (set by the animation codecs: GIF, APNG, WebP,
 *  FLIC, ANI, Aseprite, animated Xcursor, ...), or a single frame placed on a
 *  larger logical screen.  Still multi-image files (icon sizes, TIFF / DCX /
 *  MIFF pages, DDS / KTX mipmaps, layers exposed as frames) are not.
 *  Hand-built animations must set info.is_animated. */
bool xxvis_is_animation(const xx_image *image);

/** Frame @p frame as it is shown, as a new malloc'ed *width x *height x 4
 *  RGBA buffer, or NULL: for an animation (xxvis_is_animation) the frame
 *  composed onto the logical screen, replaying earlier frames with their
 *  dispose / blend (frames that already hold the whole picture use blend 1
 *  and come back unchanged); for a still the requested frame unchanged, at its
 *  own size. */
uint8_t *xxvis_frame_pixels(const xx_image *image, size_t frame, uint32_t *width, uint32_t *height);

/** Like xxvis_frame_pixels, but always a logical-screen sized buffer
 *  (image->width x height, or frame 0's size when those are 0): an animation
 *  frame composed; a still frame unchanged when it has the screen's size and
 *  no offset, else the frame alone (never blended with other frames) at its
 *  offset on a transparent screen, clipped.  A new malloc'ed buffer, or NULL. */
uint8_t *xxvis_compose_frame(const xx_image *image, size_t frame);

/** Scales the stored pixels of frame @p frame into @p dst (dst_w * dst_h * 4
 *  RGBA). Each shrinking axis uses area-weighted, premultiplied-alpha BOX;
 *  unchanged/enlarging axes use pixel-centred nearest neighbours, as in
 *  XXVIS_RESAMPLE_BOX. Frame offsets and animation composition are not applied.
 *  Returns false for an unavailable frame or invalid dimensions/buffers. */
bool xxvis_scale_frame(const xx_image *image, size_t frame, uint8_t *dst, uint32_t dst_w, uint32_t dst_h);

/* ---- in-place transforms ----------------------------------------------------
 * Pixel edits (transforms, size changes, adjustments and text drawing) require
 * at least one decoded frame. Metadata-only images from xx_image_inspect_*
 * return XX_IMAGE_ERR_ARGUMENT, including for no-op parameters. Decode with
 * xx_image_load_* before editing.
 *
 * Transforms change every frame, the logical screen (width / height), the frame
 * offsets of animations and the resolution (dpi x / y), so the image stays
 * consistent.  On failure the image is left unchanged.  Properties and the
 * source bytes are not touched. */

/** Rotates by @p quarter_turns * 90 degrees: n > 0 clockwise (right), n < 0
 *  counter-clockwise (left).  Only n mod 4 matters: rotate(0), rotate(4) and
 *  rotate(-4) change nothing; rotate(-1) == rotate(3). */
xx_image_status xxvis_rotate(xx_image *image, int quarter_turns);

/** Mirrors left-right (@p horizontal true) or top-bottom. */
xx_image_status xxvis_flip(xx_image *image, bool horizontal);

/** Keeps the rectangle (x, y, width, height) of the logical screen.  The
 *  rectangle must lie inside it and be non-empty.  Frames are cut to it; a
 *  fully excluded animation update becomes a 1 x 1 no-op outside the screen,
 *  retaining its timing and controls. Its alpha preserves GIF background
 *  selection. If cropping removes the last stored GIF transparency, playback
 *  may be baked into full-screen replacement frames without changing source
 *  metadata. Storage can then grow to frame_count * width * height * 4 bytes.
 *  A fully excluded still-image page remains a transparent 1 x 1 at (0, 0). */
xx_image_status xxvis_crop(xx_image *image, uint32_t x, uint32_t y, uint32_t width, uint32_t height);

/** Applies an EXIF / TIFF Orientation value (1..8) so the image looks the way
 *  the camera meant: 1 none, 2 flip horizontal, 3 rotate 180, 4 flip vertical,
 *  5 transpose, 6 rotate right, 7 transverse, 8 rotate left.  Other values:
 *  XX_IMAGE_ERR_ARGUMENT. */
xx_image_status xxvis_apply_orientation(xx_image *image, int orientation);

/* ---- size -------------------------------------------------------------------
 * Frame rectangles use the logical screen's scale factors. Alpha is handled
 * premultiplied, so
 * transparent pixels never bleed their colour into neighbours.
 * Nearest-neighbour animations use the logical screen's pixel-centre grid
 * for both patch bounds and pixel selection, clipped to that screen. A patch
 * sampled nowhere becomes a 1 x 1 no-op at (screen width, 0), retaining its
 * timing and controls. If GIF sampling removes its last stored transparency,
 * playback may be baked into full-screen replacement frames to retain the
 * original background without editing source metadata; storage can then grow
 * to frame_count * width * height * 4 bytes. Other images and filters scale
 * and round each frame's size and offsets individually. */

typedef enum xxvis_resample {
    XXVIS_RESAMPLE_NEAREST = 0, /* nearest neighbour */
    XXVIS_RESAMPLE_BILINEAR,    /* bilinear (2 x 2), pixel centres aligned */
    XXVIS_RESAMPLE_BICUBIC,     /* Catmull-Rom (4 x 4), clamped to 0..255 */
    XXVIS_RESAMPLE_BOX          /* area average: best for shrinking; enlarging = nearest */
} xxvis_resample;

/** Scales to @p width x @p height.  One of them may be 0: it is then computed
 *  from the other to keep the aspect ratio (rounded, at least 1).  Both 0, or
 *  a result above 65535: XX_IMAGE_ERR_ARGUMENT. */
xx_image_status xxvis_resize(xx_image *image, uint32_t width, uint32_t height, xxvis_resample method);

/** Scales to fit inside @p box_w x @p box_h keeping the aspect ratio, then pads
 *  to exactly that size with the image centred (left / top get the smaller
 *  half of an odd padding).  @p background (0xRRGGBBAA) fills the padding;
 *  0 is transparent. Each independent still page is padded separately.
 *  With animation padding, resized frames are composed and
 *  stored as full-canvas replacement frames, preserving timing and loop count.
 *  Storage for stills and animations can grow to
 *  frame_count * box_w * box_h * 4 bytes. */
xx_image_status xxvis_contain(xx_image *image, uint32_t box_w, uint32_t box_h, uint32_t background, xxvis_resample method);

/** Scales to cover @p box_w x @p box_h keeping the aspect ratio, then crops the
 *  centre to exactly that size (left / top lose the smaller half). Excluded
 *  animation updates follow xxvis_crop's no-op and GIF-background rules. */
xx_image_status xxvis_cover(xx_image *image, uint32_t box_w, uint32_t box_h, xxvis_resample method);

/* ---- pixel adjustments --------------------------------------------------------
 * Applied to every frame.  Colour adjustments leave alpha unchanged unless
 * stated.  Results are rounded and clamped to 0..255. */

/** RGB = 255 - RGB. */
xx_image_status xxvis_invert(xx_image *image);

/** @p brightness and @p contrast in -100..100 (0 = unchanged).
 *  v' = (v - 128) * f + 128 + brightness * 255 / 100, where
 *  f = 100 / (100 - contrast) for contrast > 0 (contrast 100 is a hard
 *  threshold at 128) and f = (100 + contrast) / 100 otherwise. */
xx_image_status xxvis_brightness_contrast(xx_image *image, int brightness, int contrast);

/** alpha' = alpha * percent / 100, @p percent 0..100.
 *  Source encoding info stays unchanged. GIF composition also considers the
 *  current pixels' alpha when choosing its initial and disposal background. */
xx_image_status xxvis_opacity(xx_image *image, int percent);

/** HSL adjustment: hue rotation in degrees (-180..180), saturation and
 *  lightness in -100..100.  Saturation s' = s * (1 + saturation / 100) for
 *  negative values and s + (1 - s) * saturation / 100 for positive; lightness
 *  likewise towards 0 or 1.  (0, 0, 0) changes nothing (exactly). */
xx_image_status xxvis_hsl(xx_image *image, int hue, int saturation, int lightness);

/** Gaussian blur, standard deviation @p sigma pixels (0 = unchanged, at most
 *  100), separable, edges clamped, premultiplied alpha. */
xx_image_status xxvis_blur(xx_image *image, double sigma);

/** Unsharp mask: v' = v + (v - blur(v, sigma)) * amount / 100 where
 *  |v - blur| > @p threshold (0..255).  @p amount 0..500 percent. */
xx_image_status xxvis_sharpen(xx_image *image, double sigma, int amount, int threshold);

/** Stretches each RGB channel linearly so its darkest value among pixels
 *  with alpha > 0 becomes 0 and its brightest 255.  A flat channel is left
 *  unchanged. */
xx_image_status xxvis_normalise(xx_image *image);

typedef enum xxvis_filter {
    XXVIS_FILTER_GRAYSCALE = 0, /* luma 0.299 R + 0.587 G + 0.114 B */
    XXVIS_FILTER_SEPIA,         /* the common sepia matrix (0.393 0.769 0.189 / 0.349 0.686 0.168 / 0.272 0.534 0.131) */
    XXVIS_FILTER_EMBOSS,        /* 3 x 3 emboss kernel, bias 128 */
    XXVIS_FILTER_EDGES,         /* 3 x 3 Laplacian (8 neighbours) */
    XXVIS_FILTER_SMOOTH,        /* 3 x 3 box */
    XXVIS_FILTER_SHARPEN,       /* 3 x 3 sharpen (centre 5, cross -1) */
    XXVIS_FILTER_POSTERIZE,     /* 4 levels per channel */
    XXVIS_FILTER_SOLARIZE,      /* invert values above 128 */
    XXVIS_FILTER_COUNT
} xxvis_filter;

xx_image_status xxvis_apply_filter(xx_image *image, xxvis_filter filter);
const char *xxvis_filter_name(xxvis_filter filter); /* "grayscale", ...; "" outside */

/** Convolution with a @p size x @p size kernel (odd, 1..15), row-major:
 *  v' = sum(k * v) / divisor + bias, on RGB (alpha unchanged), edges clamped.
 *  @p divisor 0 means the kernel sum, or 1 when that is 0. */
xx_image_status xxvis_convolve(xx_image *image, const float *kernel, int size, float divisor, float bias);

typedef enum xxvis_dither_method {
    XXVIS_DITHER_NONE = 0,       /* nearest palette colour */
    XXVIS_DITHER_FLOYD_STEINBERG,
    XXVIS_DITHER_ATKINSON,
    XXVIS_DITHER_BAYER4,         /* ordered, 4 x 4 */
    XXVIS_DITHER_BAYER8          /* ordered, 8 x 8 */
} xxvis_dither_method;

/** Reduces every pixel's RGB to a colour of @p palette (0xRRGGBBAA entries,
 *  alpha of the entries ignored) with the given method; @p palette NULL means
 *  black and white.  @p count 2..256.  Alpha is kept. */
xx_image_status xxvis_dither(xx_image *image, const uint32_t *palette, uint32_t count, xxvis_dither_method method);

/* ---- text ---------------------------------------------------------------------
 * Built-in 8 x 8 bitmap font for printable ASCII (32..126); other code points
 * draw as '?'.  '\n' starts a new line (line height 10 * scale). */

/** Size in pixels of @p text drawn at @p scale (1..16). */
void xxvis_text_size(const char *text, uint32_t scale, uint32_t *width, uint32_t *height);

/** Draws @p text with its top-left corner at (x, y) of the logical screen in
 *  @p rgba (alpha blended) into every frame, clipped.  @p scale 1..16. */
xx_image_status xxvis_draw_text(xx_image *image, int32_t x, int32_t y, const char *text, uint32_t rgba, uint32_t scale);

/* ---- charts -------------------------------------------------------------------
 * Each function renders a new image into @p out (initialised by the call; free
 * it with xx_image_free): background, plot area with axes, ticks with labels,
 * optional grid, title and axis labels, and the data.  Non-finite values are
 * skipped.  Axis ranges are taken from the data and rounded outward to "nice"
 * tick steps (1, 2, 5 x 10^n). */

typedef enum xxvis_colormap {
    XXVIS_COLORMAP_VIRIDIS = 0,
    XXVIS_COLORMAP_GRAY,
    XXVIS_COLORMAP_HEAT,    /* black - red - yellow - white */
    XXVIS_COLORMAP_BLUE_RED /* diverging: blue - white - red */
} xxvis_colormap;

/** Colour of @p t (clamped to 0..1) as 0xRRGGBBFF. */
uint32_t xxvis_colormap_color(xxvis_colormap map, double t);

typedef struct xxvis_chart_style {
    uint32_t width, height;  /* image size, default 640 x 480 */
    uint32_t background;     /* default 0xFFFFFFFF */
    uint32_t foreground;     /* axes, ticks, text; default 0x000000FF */
    uint32_t grid_color;     /* default 0xDDDDDDFF */
    const uint32_t *colors;  /* series / point colours, NULL = built-in 8-colour cycle */
    size_t color_count;
    const char *title;       /* NULL or "" = none */
    const char *x_label;
    const char *y_label;
    bool grid;               /* default true */
    uint32_t text_scale;     /* default 1 */
    xxvis_colormap colormap; /* heatmap / hex density, default viridis */
} xxvis_chart_style;

void xxvis_chart_style_init(xxvis_chart_style *style);

/** Points (x[i], y[i]) as filled discs of @p point_radius pixels (0 = 2). */
xx_image_status xxvis_chart_scatter(xx_image *out, const xxvis_chart_style *style, const double *x, const double *y, size_t count, uint32_t point_radius);

/** @p series_count lines of @p count points each: series s is ys[s][0..count);
 *  x positions from @p x (NULL = 0, 1, 2, ...).  @p names (NULL allowed, or
 *  NULL entries) draw a legend. */
xx_image_status xxvis_chart_series(xx_image *out, const xxvis_chart_style *style, const double *x, const double *const *ys, size_t series_count, size_t count,
                                   const char *const *names);

/** Grid of @p rows x @p columns cells, values row-major (row 0 at the top),
 *  coloured by the colormap from the minimum to the maximum value; a colour
 *  scale bar on the right. Distinct finite minimum and maximum values map to
 *  the colormap endpoints; a constant finite input uses its midpoint. */
xx_image_status xxvis_chart_heatmap(xx_image *out, const xxvis_chart_style *style, const double *values, size_t columns, size_t rows);

/** Hexagonal binning (pointy-top hexagons of @p hex_radius pixels, 0 = 10) of
 *  the points; each hexagon coloured by its count, empty hexagons not drawn;
 *  a colour scale bar on the right. */
xx_image_status xxvis_chart_hexbin(xx_image *out, const xxvis_chart_style *style, const double *x, const double *y, size_t count, uint32_t hex_radius);

/* ---- conversion ------------------------------------------------------------------ */

/** Loads @p in and saves it as @p out; @p codec NULL picks it from @p out's
 *  extension; @p options NULL = defaults. */
xx_image_status xxvis_convert_file(const char *in, const char *out, const xx_image_codec *codec, const xx_image_save_options *options);

#ifdef __cplusplus
}
#endif

#endif /* XXVIS_H */
