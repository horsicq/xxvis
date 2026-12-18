/* Copyright (c) 2026 hors<horsicq@gmail.com>
 * SPDX-License-Identifier: MIT
 * One damage batch per process; the Python runner enforces a 5s batch limit. */
#include "xxfclib/formats/image/xx_image.h"
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv)
{
    FILE *manifest;
    char path[4096];
    unsigned count = 0;
    if (argc != 2 || !(manifest = fopen(argv[1], "rb"))) return 1;
    while (fgets(path, sizeof(path), manifest)) {
        size_t len = strlen(path);
        xx_image img;
        xx_image_status st;
        if (++count > 64 || !len || path[len - 1] != '\n') { fclose(manifest); return 1; }
        path[--len] = 0;
        if (len && path[len - 1] == '\r') path[--len] = 0;
        st = xx_image_load_file(path, NULL, NULL, &img);
        printf("%d\n", (int)st);
        fflush(stdout);
        xx_image_free(&img);
    }
    fclose(manifest);
    return count ? 0 : 1;
}
