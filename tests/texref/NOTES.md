# texref: pure-Python reference decoders (test oracles)

Independent implementations written from the format specifications, from
memory of those specifications (no network, no other source code was read).
Pure standard library, slow by design. **Nothing here was compared against an
external decoder, encoder output or conformance vectors**: `selftest.py` only
checks facts that can be derived by hand from the specs, internal consistency
and robustness. Treat a mismatch with the C decoder as "one of the two is
wrong" and check the points listed under "Uncertain" first.

## Conventions

- Images: RGBA8, row-major, top-down, `w*h*4` bytes. Blocks in raster order,
  `ceil(w/bw)` per row; texels outside `w`/`h` are dropped.
- Too little input data, unsupported sizes/footprints raise `ValueError`.
- ETC/EAC blocks are big-endian 64-bit words; texel `k = x*4 + y`
  (column-major). ETC1/ETC2 index bit `k` (LSB) and `16+k` (MSB); EAC 3-bit
  indices MSB-first, texel 0 in bits 47..45.
- `decode_eac_r11/rg11` return the 11-bit value of the spec: unsigned
  `clamp(base*8+4 + mod*mul*8, 0, 2047)`, signed `clamp(base*8 + mod*mul*8,
  -1023, 1023)` with base -128 treated as -127; `mul == 0` uses `mod` instead
  of `mod*mul*8`. No conversion to 16 bit / float is done.
- ASTC: block = little-endian 128-bit integer. Output is "decode to UNORM8":
  endpoints expanded `(c<<8)|c` (or `(c<<8)|0x80` for RGB when `srgb=True`;
  alpha always `(c<<8)|c`), `(c0*(64-w)+c1*w+32)>>6`, top 8 bits. With
  `srgb=True` the returned bytes are still sRGB-encoded (no linearisation).
  Void-extent: top 8 bits of each 16-bit component (same for sRGB).
  Error block = opaque magenta for the whole block; `decode_astc_block`
  returns `None`.
- PVRTC: 8-byte word = LE uint32 modulation data, then LE uint32 colour data
  (colour A in bits 0..15 with bit 0 = modulation mode flag, colour B in bits
  16..31). Words in Morton order: Y bits in even positions, X bits in odd
  positions, surplus high bits of the larger dimension prepended. Low-res
  colour samples sit at texel (2,2) of a 4bpp word and (4,2) of a 2bpp word;
  edges wrap around.

## Decisions that the spec leaves open or that are deliberate

- **ETC1 differential overflow**: base2 = (base + delta) & 31 (wrap modulo 32,
  as common ETC1 software decoders do). `is_etc1_valid_block()` is False for
  such blocks; ETC2 decoders treat them as T/H/planar.
- **ETC2 punchthrough**: bit 33 is the opaque bit; blocks are never
  "individual". With opaque = 0: modifier tables become (0, +large, 0, -large)
  and index 2 is transparent (0,0,0,0) in differential, T and H modes. Planar
  blocks are always opaque whatever the opaque bit says.
- **ASTC errors**: reserved block modes, weight grid larger than the
  footprint, more than 64 weights, weight bits outside 24..96, dual plane with
  4 partitions, more than 18 colour values, colour quantisation below 6
  levels (not enough bits), any HDR endpoint mode (2, 3, 7, 11, 14, 15), HDR
  void-extent (bit 9 set), void-extent with bits 10..11 != 11, void-extent
  coordinates not all-ones with min >= max in s or t.
- `random_valid_block` picks the weight configuration uniformly among the
  (grid w, grid h, weight levels, dual) combinations legal for the footprint,
  so big footprints need roughly `16 * number of configs` blocks to see them
  all (the self-test does that).
- PVRTC accepts any power-of-two size of at least one word per direction
  (4x4 at 4bpp, 8x4 at 2bpp); with a single word in a direction P and Q (or R)
  are the same word. PVRTexTool itself never produces textures below 8x8
  (4bpp) / 16x8 (2bpp), so that behaviour is unverified.

## Uncertain points (written from memory; verify these first on a mismatch)

ETC2 / EAC
1. T/H/planar bit layouts and the H-mode distance index
   `(bit34<<2)|(bit32<<1)|(base1 >= base2)` (comparison on the 24-bit RGB of
   the 4->8 bit expanded colours). Fairly confident.
2. The 16x8 EAC modifier table: fairly confident, not cross-checked.
3. Punchthrough planar = always opaque: this is what Mesa does as far as I
   remember; the spec wording was not re-read.
4. Signed R11: base -128 -> -127 and the clamp range -1023..1023.

ASTC
5. Position of the dual-plane colour component selector when extra CEM bits
   exist: implemented as weights (top), then the extra CEM bits directly below
   the weights, then the 2 CCS bits below those.
6. The trit/quint BISE decode equations, the colour (A/B/C/D) and weight
   unquantisation tables. The self-test proves the trit/quint tables are
   bijective onto all 243/125 tuples and that the unquantised sets are
   symmetric, contain both extremes and, for weights 2..12 levels and colours
   6 and 12 levels, equal the value sets I remember; the mapping order inside
   a set is not independently checked.
7. `select_partition` / `hash52`: written from memory; no test vector was
   available, the self-test only checks that the decoder uses it consistently.
8. Mode 9/13 (base+offset): blue contraction is applied before the final
   clamp to 0..255, arithmetic shifts on possibly negative values (Python `>>`
   floors, like the spec's arithmetic shift).
9. Colour quantisation level = the largest of 6..256 whose BISE size fits in
   the available bits (`128 - 17 or 29 - weight bits - extra CEM bits - 2 if
   dual`). Colour data is read upward from bit 17 (1 partition) or 29.
10. Void-extent with `srgb=True` returns the top 8 bits unchanged.
11. HDR void-extent is reported as an error even when its coordinates are
    valid (LDR profile).

PVRTC (most at risk: reproduced from memory of PVRTDecompress.cpp)
12. 4bpp upscale `(v>>6)+(v>>1)` for RGB and `(v>>4)+v` for alpha with
    v = 16x the 5-bit (4-bit alpha) bilinear sum; 2bpp `(v>>7)+(v>>2)` and
    `(v>>5)+(v>>1)` with v = 32x. Final mix `(A*(8-m)+B*m)/8` on the upscaled
    8-bit values.
13. The reference code stores the 4bpp intermediate arrays transposed and
    compensates when writing; here everything is plain (x, y), which should be
    equivalent.
14. 2bpp interpolated mode: bit 0 of the modulation word selects H/V-only
    (then bit 20 selects V-only and texel (4,2) takes bit 21 for both bits);
    texel (0,0) always takes bit 1 for both bits; missing texels are
    `(sum of 4 + 2)/4` (HV) or `(sum of 2 + 1)/2` on the 0/3/5/8 values of the
    neighbours, which may belong to neighbouring words (wrapping) that use a
    different mode. 2bpp has no punch-through.
15. 4bpp modulation values: mode 0 -> 0,3,5,8; mode 1 -> 0,4,4 with alpha 0
    (RGB still blended), 8.
16. Colour A/B field layouts (A: 1555 with 4-bit blue / 3443; B: 555 / 3444)
    and their expansion to 5/5/5/4 bits by bit replication (3-bit alpha is
    shifted left by one, low bit 0).

## Known deviations

- No ASTC HDR, no 3D blocks, no PVRTC2, no ETC2 sRGB variants (the sRGB ETC2
  formats decode to the same bytes), no conversion of EAC 11-bit values.
