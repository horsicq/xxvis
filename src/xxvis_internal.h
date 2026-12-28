/* Copyright (c) 2026 hors<horsicq@gmail.com>. SPDX-License-Identifier: MIT */
#ifndef XXVIS_INTERNAL_H
#define XXVIS_INTERNAL_H

#include "xxvis/xxvis.h"

/* A borrowed logical-screen canvas after drawing, before disposal. Returning
 * false aborts the replay. The callback must not change the source image. */
typedef bool (*xv_composed_frame_fn)(const uint8_t *rgba, uint32_t width, uint32_t height, size_t frame, void *user);
bool xv_for_each_composed_frame(const xx_image *image, xv_composed_frame_fn callback, void *user);
bool xv_has_alpha(const xx_image *image);
/* Valid nonempty RGBA buffers; shrinking axes use exact pixel coverage,
 * other axes use pixel-centred nearest neighbours. */
void xv_resample_box(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, uint32_t dw, uint32_t dh);

#endif
