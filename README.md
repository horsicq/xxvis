# xxvis

C11 helpers for displaying and editing images loaded by xxfclib. They compose
animation frames, resize and adjust images, and draw text and charts.

Build with CMake and a sibling xxfclib checkout, then link `xxvis::xxvis`.
See the [public API](include/xxvis/xxvis.h). License: [MIT](LICENSE).

Pixel edits require decoded frames from `xx_image_load_*`. Inspection with
`xx_image_inspect_*` returns metadata without pixels; transforms, size changes,
adjustments and text drawing return `XX_IMAGE_ERR_ARGUMENT` for these objects,
including when their parameters would otherwise produce a no-op.

With `XXVIS_BUILD_TESTS=ON`, CTest runs the native unit suite on POSIX even
when Python is installed. Python enables the decoder oracles; Pillow is
required for their image references. Windows decoder children retain Job
Object limits. POSIX decoder children run in a separate process group with
wall-clock and output limits and RSS sampled through `ps` at most every
50 ms; Linux also applies `RLIMIT_AS`. The sampled RSS limit can overshoot
between checks. These limits cover children that remain in that group.
Hosts without the required monitoring explicitly skip the oracles with
status 77; the native unit suite remains registered with a CTest timeout.
The POSIX unit suite has no built-in memory cap, so use an external limit
when running its decoder stress cases on a constrained host.

The composition oracle generates its own ICO, TIFF, DCX, DDS, GIF, APNG,
WebP, ANI and Xcursor fixtures. They are repeatable for the same Pillow build;
the log identifies its version. An optional Pillow `Tests/images` corpus can
extend the checks. Set `XXVIS_COMPOSE_CORPUS` and `XXVIS_COMPOSE_FFMPEG` in
CMake, or pass `--corpus DIR` and `--ffmpeg EXE` directly:

```sh
python3 -IB tests/oracle_compose.py build/xxvis_dump build/compose gen_ico --no-ffmpeg
```

The script also accepts `XXVIS_PILLOW_CORPUS` and `XXVIS_FFMPEG` from the
environment, and searches PATH for ffmpeg by default. Set
`XXVIS_COMPOSE_USE_FFMPEG=OFF` or use `--no-ffmpeg` to disable it. Missing
optional corpus files print `SKIP`; generated cases continue. Existing files
that cannot be read, decoder errors and failed configured reference processes
remain failures. Without ffmpeg, differences from Pillow remain failures.
For example, the full `gen_` run with Pillow 10.4/11.3 reports 195 differing
pixels in `gen_gif_disposal_4`. This existing divergence remains a failure;
FFmpeg 7.1 agrees with xxvis for that frame when enabled as an alternate
reference.
Exit 77 means Pillow or process limits were unavailable, or no selected
comparisons could run.
