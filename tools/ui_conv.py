"""Pure-Python UI graphics converters and atlas compositors for Ouendan 1 -> Ouendan 2."""

from dataclasses import dataclass
import hashlib
import math
import struct
import zlib

from compress import decompress_auto, lz77_compress

OAM_SHAPE_SIZE = {
    (0, 0): (8, 8),
    (0, 1): (16, 16),
    (0, 2): (32, 32),
    (0, 3): (64, 64),
    (1, 0): (16, 8),
    (1, 1): (32, 8),
    (1, 2): (32, 16),
    (1, 3): (64, 32),
    (2, 0): (8, 16),
    (2, 1): (8, 32),
    (2, 2): (16, 32),
    (2, 3): (32, 64),
}


def bgr555_to_rgb(val: int) -> tuple[int, int, int]:
    return (
        ((val >> 0) & 31) * 255 // 31,
        ((val >> 5) & 31) * 255 // 31,
        ((val >> 10) & 31) * 255 // 31,
    )


def write_png(path: str, w: int, h: int, rgba: bytes | bytearray) -> None:
    def chunk(ct: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + ct
            + data
            + struct.pack(">I", zlib.crc32(ct + data) & 0xFFFFFFFF)
        )

    raw = bytearray()
    row_bytes = w * 4
    for y in range(h):
        raw.append(0)
        raw.extend(rgba[y * row_bytes : (y + 1) * row_bytes])
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + chunk(b"IEND", b"")
        )


def decode_ntft(ntft_raw: bytes, ntfp_raw: bytes, width: int) -> tuple[int, int, bytearray, list[int]]:
    ntft = decompress_auto(ntft_raw)
    ntfp = decompress_auto(ntfp_raw)
    cols = [struct.unpack_from("<H", ntfp, i * 2)[0] for i in range(len(ntfp) // 2)]
    bpp = 4 if len(cols) <= 16 else 8
    total_px = len(ntft) * (2 if bpp == 4 else 1)
    height = total_px // width
    idx = bytearray(width * height)
    if bpp == 4:
        for i in range(width * height):
            b = ntft[i >> 1]
            idx[i] = (b >> 4) if (i & 1) else (b & 0xF)
    else:
        idx[:] = ntft[: width * height]
    return width, height, idx, cols


def encode_ntft(idx: bytearray | bytes, bpp: int) -> bytes:
    if bpp == 8:
        return bytes(idx)
    if bpp != 4:
        raise ValueError(f"Unsupported bpp: {bpp}")
    out = bytearray(len(idx) // 2)
    for i in range(0, len(idx), 2):
        out[i >> 1] = (idx[i] & 0xF) | ((idx[i + 1] & 0xF) << 4)
    return bytes(out)


def render_ntft_to_rgba(ntft_raw: bytes, ntfp_raw: bytes, width: int) -> tuple[int, int, bytes]:
    w, h, idx, cols = decode_ntft(ntft_raw, ntfp_raw, width)
    rgba = bytearray(w * h * 4)
    for i, ci in enumerate(idx):
        if ci == 0:
            continue
        r, g, b = bgr555_to_rgb(cols[ci] if ci < len(cols) else 0)
        o = i * 4
        rgba[o : o + 4] = bytes((r, g, b, 255))
    return w, h, bytes(rgba)


def extract_o1_song_titles(ntft_raw: bytes, ntfp_raw: bytes) -> list[tuple[int, int, list[float]]]:
    """Extract O1 stages 1..15 song title alpha masks (w, h, alphas[0..1]) from songtitle.ntft_."""
    w, _, idx, cols = decode_ntft(ntft_raw, ntfp_raw, 256)
    # Index 0 is transparent key (green). Map each palette index 1..15 to text luminance/alpha.
    # Indices with dominant green background bleed (< 140 brightness and G > R+30) get low/zero alpha.
    idx_alpha = [0.0] * len(cols)
    for ci in range(1, len(cols)):
        r, g, b = bgr555_to_rgb(cols[ci])
        if g > r + 30:
            # Dominant green background/frame bleed (e.g. pal[8, 9, 11])
            idx_alpha[ci] = 0.0
        elif r >= 150 or b >= 140:
            # Neutral white/light-gray anti-aliased glyph strokes (pal[12..15])
            lum = (0.299 * r + 0.587 * g + 0.114 * b) / 248.0
            idx_alpha[ci] = min(1.0, max(0.0, lum))
        elif r >= 70 and b >= 60:
            # Neutral mid-gray edge AA
            idx_alpha[ci] = min(0.55, max(0.0, ((r + b) / 2.0 - 40.0) / 180.0))
        else:
            # Dark/shadow fringe
            idx_alpha[ci] = 0.0

    glyphs: list[tuple[int, int, list[float]]] = []
    for st in range(1, 16):
        y0 = (st - 1) * 32
        band_w, band_h = w, 30
        alphas = [0.0] * (band_w * band_h)
        min_x, max_x = band_w, -1
        min_y, max_y = band_h, -1
        # Extract strictly inside the O1 songtitle comic frame (top border y<=3, bottom y>=25, left x<=4, slanted right)
        for by in range(4, 25):
            row_off = (y0 + by) * w
            max_bx = 158 - (by * 8) // 22
            for bx in range(5, max_bx):
                a = idx_alpha[idx[row_off + bx]]
                if a > 0.08:
                    alphas[by * band_w + bx] = a
                    if bx < min_x:
                        min_x = bx
                    if bx > max_x:
                        max_x = bx
                    if by < min_y:
                        min_y = by
                    if by > max_y:
                        max_y = by
        if max_x < min_x:
            glyphs.append((1, 1, [0.0]))
            continue
        cw = max_x - min_x + 1
        ch = max_y - min_y + 1
        cropped = []
        for cy in range(ch):
            for cx in range(cw):
                cropped.append(alphas[(min_y + cy) * band_w + (min_x + cx)])
        glyphs.append((cw, ch, cropped))
    return glyphs


def _resample_alpha_bilinear(
    src_w: int, src_h: int, src: list[float], dst_w: int, dst_h: int
) -> list[float]:
    dst = [0.0] * (dst_w * dst_h)
    if dst_w <= 0 or dst_h <= 0:
        return dst
    sx_scale = src_w / dst_w
    sy_scale = src_h / dst_h
    for dy in range(dst_h):
        fy = (dy + 0.5) * sy_scale - 0.5
        y0 = max(0, min(src_h - 1, int(math.floor(fy))))
        y1 = max(0, min(src_h - 1, y0 + 1))
        wy = max(0.0, min(1.0, fy - y0))
        for dx in range(dst_w):
            fx = (dx + 0.5) * sx_scale - 0.5
            x0 = max(0, min(src_w - 1, int(math.floor(fx))))
            x1 = max(0, min(src_w - 1, x0 + 1))
            wx = max(0.0, min(1.0, fx - x0))
            v00 = src[y0 * src_w + x0]
            v10 = src[y0 * src_w + x1]
            v01 = src[y1 * src_w + x0]
            v11 = src[y1 * src_w + x1]
            val = (
                v00 * (1 - wx) * (1 - wy)
                + v10 * wx * (1 - wy)
                + v01 * (1 - wx) * wy
                + v11 * wx * wy
            )
            dst[dy * dst_w + dx] = val
    return dst


def _fit_size(src_w: int, src_h: int, max_w: int, max_h: int) -> tuple[int, int]:
    scale = min(max_w / max(1, src_w), max_h / max(1, src_h))
    dw = max(1, int(round(src_w * scale)))
    dh = max(1, int(round(src_h * scale)))
    return min(max_w, dw), min(max_h, dh)


def _nearest_pal_index(r: int, g: int, b: int, cols: list[int], allowed: list[int]) -> int:
    best_i = allowed[0]
    best_d = 10**12
    for ci in allowed:
        pr, pg, pb = bgr555_to_rgb(cols[ci])
        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if d < best_d:
            best_d = d
            best_i = ci
    return best_i


def patch_mvs_mcoop_song_atlas(
    ntft_raw: bytes,
    ntfp_raw: bytes,
    glyphs: list[tuple[int, int, list[float]]],
    slot_map: dict[int, int],
    *,
    single_red_only: bool = False,
) -> bytes:
    """
    Patch O2 mvs_song1/2 or mcoop_song1/2 (256x512 4bpp).

    slot_map: {atlas_song_slot_idx: o1_stage_1based}
      - For *_song1: slots 0..9 -> stages 1..10
      - For *_song2: slots 0..4 -> stages 11..15 (slots 5..8 preserved untouched)
    """
    w, h, idx, cols = decode_ntft(ntft_raw, ntfp_raw, 256)
    assert (w, h) == (256, 512)

    # Identify black outline index, white text index, and smooth shading indices per bar color.
    black_idx = _nearest_pal_index(0, 0, 0, cols, list(range(1, len(cols))))
    white_idx = _nearest_pal_index(255, 255, 255, cols, list(range(1, len(cols))))

    # Classify non-zero palette indices (excluding black/white) into blue-ish vs red-ish ramps for AA
    blue_ramp = [ci for ci in range(1, len(cols)) if bgr555_to_rgb(cols[ci])[2] > bgr555_to_rgb(cols[ci])[0] + 15]
    red_ramp = [ci for ci in range(1, len(cols)) if bgr555_to_rgb(cols[ci])[0] > bgr555_to_rgb(cols[ci])[2] + 15]
    if not blue_ramp:
        blue_ramp = list(range(2, len(cols) - 1))
    if not red_ramp:
        red_ramp = list(range(2, len(cols) - 1))

    def patch_single_bar(y0: int, o1_stage: int, is_red: bool) -> None:
        # Bar inner comic strip area spans x=24..181, y=y0+8 .. y0+19 (outer borders at dy=7 and dy=20..21)
        # Preserve left musical note (x=0..23) and top tab/border!
        # Wait: dy=3..6 on the right hold tall kanji tops of the previous title -> clear x=24..181, dy=3..19
        # Wait carefully: top border of the bar itself is at dy=7 (x=24..184 = 1), and dy=3..6 is empty ABOVE the bar except title tops!
        # Let's clear dy=3..6 (x=24..181) to 0 (transparent), dy=7 to 1 (top black border), and dy=8..19 (x=24..181) to clean vertical gradient!
        # Sample clean background column at x=182..184 for dy=8..19 if non-title, or use clean horizontal gradient strip
        # Actually row dy=8..19 from clean x=24..30 of a clean color ramp:
        # In mvs_song1 blue bar (y0=1): dy=8=1(border), dy=9..12=mid-blue, dy=13..16=light-blue(5), dy=17..19=dark-blue(3)
        # In red bar: dy=8=1(border), dy=9..19=red ramp
        if is_red:
            strip_cols = [cols[ci] for ci in red_ramp]
            # Pick dark, mid, bright red tones from palette
            mid_idx = _nearest_pal_index(175, 45, 50, cols, red_ramp)
            lite_idx = _nearest_pal_index(205, 110, 115, cols, red_ramp)
            deep_idx = _nearest_pal_index(145, 25, 30, cols, red_ramp)
            aa_indices = sorted(set(red_ramp + [black_idx, white_idx]))
            bg_rows = {
                7: black_idx,
                8: black_idx,
                9: mid_idx,
                10: lite_idx,
                11: lite_idx,
                12: lite_idx,
                13: mid_idx,
                14: mid_idx,
                15: deep_idx,
                16: deep_idx,
                17: deep_idx,
                18: deep_idx,
                19: deep_idx,
            }
        else:
            lite_idx = _nearest_pal_index(115, 175, 195, cols, blue_ramp)
            mid_idx = _nearest_pal_index(45, 155, 185, cols, blue_ramp)
            deep_idx = _nearest_pal_index(25, 115, 145, cols, blue_ramp)
            aa_indices = sorted(set(blue_ramp + [black_idx, white_idx]))
            bg_rows = {
                7: black_idx,
                8: black_idx,
                9: lite_idx,
                10: lite_idx,
                11: lite_idx,
                12: mid_idx,
                13: mid_idx,
                14: mid_idx,
                15: mid_idx,
                16: deep_idx,
                17: deep_idx,
                18: deep_idx,
                19: deep_idx,
            }
        # Preserve left x=0..23 up to dy=21, clear old O2 text overflow above bar (dy=0..6, x=23..182)
        for dy in range(0, 7):
            for x in range(23, 183):
                idx[(y0 + dy) * w + x] = 0
        for dy in range(7, 20):
            bg = bg_rows[dy]
            for x in range(24, 182):
                idx[(y0 + dy) * w + x] = bg
        # Restore top outline corner at x=24..183 dy=7..8 and bottom border dy=20
        for x in range(24, 184):
            idx[(y0 + 7) * w + x] = black_idx
            idx[(y0 + 20) * w + x] = black_idx
            idx[(y0 + 21) * w + x] = black_idx

        gw, gh, ga = glyphs[o1_stage - 1]
        tw, th = _fit_size(gw, gh, 148, 13)
        scaled = _resample_alpha_bilinear(gw, gh, ga, tw, th)
        # Right-align near x=179, vertically centered across dy=6..19
        px0 = 179 - tw
        py0 = y0 + 6 + (14 - th) // 2

        # Draw 1px black outline around non-trivial glyph pixels
        for ry in range(-1, th + 1):
            yy = py0 + ry
            if not (y0 + 4 <= yy <= y0 + 20):
                continue
            for rx in range(-1, tw + 1):
                xx = px0 + rx
                if not (24 <= xx <= 182):
                    continue
                center_a = scaled[ry * tw + rx] if (0 <= rx < tw and 0 <= ry < th) else 0.0
                if center_a >= 0.42:
                    continue
                # Check 8-neighborhood for outline dilation
                max_nb = 0.0
                for oy in (-1, 0, 1):
                    ny = ry + oy
                    if not (0 <= ny < th):
                        continue
                    for ox in (-1, 0, 1):
                        nx = rx + ox
                        if 0 <= nx < tw:
                            v = scaled[ny * tw + nx]
                            if v > max_nb:
                                max_nb = v
                if max_nb >= 0.35:
                    idx[yy * w + xx] = black_idx

        # Draw crisp white/light-gray text core
        for ry in range(th):
            yy = py0 + ry
            if not (y0 + 4 <= yy <= y0 + 20):
                continue
            for rx in range(tw):
                xx = px0 + rx
                if not (24 <= xx <= 182):
                    continue
                a = scaled[ry * tw + rx]
                if a >= 0.55:
                    idx[yy * w + xx] = white_idx
                elif a >= 0.25:
                    # Smooth edge tint between white and midtone
                    v = int(255 * a)
                    idx[yy * w + xx] = _nearest_pal_index(v, v, v, cols, aa_indices)

    for song_slot, o1_stage in sorted(slot_map.items()):
        if single_red_only:
            patch_single_bar(24 + song_slot * 46, o1_stage, is_red=True)
        else:
            k = song_slot * 2
            patch_single_bar(1 + k * 23, o1_stage, is_red=False)
            patch_single_bar(1 + (k + 1) * 23, o1_stage, is_red=True)

    return lz77_compress(encode_ntft(idx, 4))


def patch_replay_mgr1(
    ntft_raw: bytes,
    ntfp_raw: bytes,
    glyphs: list[tuple[int, int, list[float]]],
    stages: list[int],
) -> bytes:
    """
    Patch O2 replay_mgr1.ntft_ (256x512 4bpp).

    Top block (blue, unselected): 19 rows @ y = 1 + i*12 (height 12), i=0..14 -> O1 stages 1..15.
    Second block (green, selected): 19 rows @ y = 229 + i*12 (height 12), i=0..14 -> O1 stages 1..15.
    Rows i=15..18 (OS15B, OSB01..03) and y=458..511 (buttons) are preserved verbatim.
    """
    w, h, idx, cols = decode_ntft(ntft_raw, ntfp_raw, 256)
    assert (w, h) == (256, 512)
    white_idx = _nearest_pal_index(255, 255, 255, cols, list(range(1, len(cols))))
    # Clean horizontal background template per block sampled from row 1 x=120..149
    for base_y, aa_cands in ((1, [5, 7, 9, 11, 13, 15]), (229, [6, 8, 10, 12, 13, 15])):
        bg_fill_col = idx[(base_y + 6) * w + 135]
        for st in stages:
            row_idx = st - 1
            ry = base_y + row_idx * 12
            # Clear interior x=2..147, dy=1..10 to uniform row bg color (preserve top/bottom row bevel & x=0..1, 148..149)
            for dy in range(1, 11):
                for x in range(2, 148):
                    idx[(ry + dy) * w + x] = bg_fill_col
            gw, gh, ga = glyphs[st - 1]
            tw, th = _fit_size(gw, gh, 140, 10)
            scaled = _resample_alpha_bilinear(gw, gh, ga, tw, th)
            px0 = 4
            py0 = ry + 1 + (10 - th) // 2
            br, bg, bb = bgr555_to_rgb(cols[bg_fill_col])
            for ry_i in range(th):
                for rx_i in range(tw):
                    a = scaled[ry_i * tw + rx_i]
                    if a >= 0.50:
                        idx[(py0 + ry_i) * w + (px0 + rx_i)] = white_idx
                    elif a >= 0.22:
                        r = int(br + (248 - br) * a)
                        g = int(bg + (248 - bg) * a)
                        b = int(bb + (248 - bb) * a)
                        idx[(py0 + ry_i) * w + (px0 + rx_i)] = _nearest_pal_index(r, g, b, cols, aa_cands)

    return lz77_compress(encode_ntft(idx, 4))


def _render_o1_hk_indexed_cell0(
    ncgr_raw: bytes, nclr_raw: bytes, ncer_raw: bytes
) -> tuple[int, int, bytearray, bytearray, list[int]]:
    """Render O1 hk/sXX cell 0 to (w, h, color_indices_4bpp, subpal_grid, nclr_256_cols)."""
    cg = decompress_auto(ncgr_raw)
    cpos = cg.find(b"RAHC")
    _, _, fmt, _, _, csz, coff = struct.unpack_from("<HHIIIII", cg, cpos + 8)
    assert fmt == 3, f"Expected 4bpp NCGR, got fmt={fmt}"
    tiles = cg[cpos + 8 + coff : cpos + 8 + coff + csz]

    cl = decompress_auto(nclr_raw)
    ppos = cl.find(b"TTLP")
    _, _, _, poff = struct.unpack_from("<IIII", cl, ppos + 8)
    pal_b = cl[ppos + 8 + poff :]
    cols = [struct.unpack_from("<H", pal_b, i * 2)[0] for i in range(len(pal_b) // 2)]

    ce = decompress_auto(ncer_raw)
    kpos = ce.find(b"KBEC")
    ncells, _, doff, _ = struct.unpack_from("<HHII", ce, kpos + 8)
    nobj, _, ptr = struct.unpack_from("<HHI", ce, kpos + 8 + doff)
    oam_start = kpos + 8 + doff + ncells * 8 + ptr

    oams = []
    for oi in range(nobj):
        a0, a1, a2 = struct.unpack_from("<HHH", ce, oam_start + oi * 6)
        y = a0 & 0xFF
        if y >= 128:
            y -= 256
        shape = (a0 >> 14) & 3
        x = a1 & 0x1FF
        if x >= 256:
            x -= 512
        hflip = (a1 >> 12) & 1
        vflip = (a1 >> 13) & 1
        sz = (a1 >> 14) & 3
        w, h = OAM_SHAPE_SIZE[(shape, sz)]
        tid = a2 & 0x3FF
        pal = (a2 >> 12) & 0xF
        oams.append((x, y, w, h, tid, pal, hflip, vflip))

    minx = min(o[0] for o in oams)
    miny = min(o[1] for o in oams)
    maxx = max(o[0] + o[2] for o in oams)
    maxy = max(o[1] + o[3] for o in oams)
    cw, ch = maxx - minx, maxy - miny
    px_ci = bytearray(cw * ch)
    px_pal = bytearray(cw * ch)

    # O1 hk/s01..s15 NCER all use 64-byte OAM tile boundary mapping (t_mul = 2)
    t_mul = 2

    for x, y, w, h, tid, pal, hf, vf in reversed(oams):
        tw, th = w // 8, h // 8
        for ty_i in range(th):
            for tx_i in range(tw):
                t_idx = tid * t_mul + ty_i * tw + tx_i
                toff = t_idx * 32
                if toff + 32 > len(tiles):
                    continue
                for py in range(8):
                    sy = 7 - py if vf else py
                    for px in range(8):
                        sx = 7 - px if hf else px
                        b = tiles[toff + sy * 4 + (sx >> 1)]
                        ci = (b >> 4) if (sx & 1) else (b & 0xF)
                        if ci == 0:
                            continue
                        dx = (x - minx) + (w - 1 - (tx_i * 8 + px) if hf else (tx_i * 8 + px))
                        dy = (y - miny) + (h - 1 - (ty_i * 8 + py) if vf else (ty_i * 8 + py))
                        px_ci[dy * cw + dx] = ci
                        px_pal[dy * cw + dx] = pal
    return cw, ch, px_ci, px_pal, cols


def remap_obj_palettes(
    nclr_raw: bytes,
    ncer_raw: bytes,
    pal_remap: dict[int, int],
) -> tuple[bytes, bytes]:
    """Remap 4bpp OBJ palette slots in an NCLR + NCER pair (leaving other slots untouched)."""
    nclr_buf = bytearray(decompress_auto(nclr_raw))
    tpos = nclr_buf.find(b"TTLP")
    assert tpos >= 0, "Missing TTLP in NCLR"
    poff = struct.unpack_from("<I", nclr_buf, tpos + 20)[0]
    pal_base = tpos + 8 + poff
    nclr_orig = bytes(nclr_buf)
    for src, dst in pal_remap.items():
        nclr_buf[pal_base + dst * 32 : pal_base + (dst + 1) * 32] = nclr_orig[
            pal_base + src * 32 : pal_base + (src + 1) * 32
        ]

    ncer_buf = bytearray(decompress_auto(ncer_raw))
    cpos = ncer_buf.find(b"KBEC")
    assert cpos >= 0, "Missing KBEC in NCER"
    ncells, bank_attr, data_off = struct.unpack_from("<HHI", ncer_buf, cpos + 8)
    base = cpos + 8 + data_off
    entry_sz = 16 if (bank_attr & 1) else 8
    oam_base = base + ncells * entry_sz
    for ci in range(ncells):
        noam, _, oam_off = struct.unpack_from("<HHI", ncer_buf, base + ci * entry_sz)
        for oi in range(noam):
            a2_off = oam_base + oam_off + oi * 6 + 4
            a2 = struct.unpack_from("<H", ncer_buf, a2_off)[0]
            old_pal = (a2 >> 12) & 0xF
            if old_pal in pal_remap:
                new_pal = pal_remap[old_pal]
                struct.pack_into("<H", ncer_buf, a2_off, (a2 & 0x0FFF) | ((new_pal & 0xF) << 12))

    return lz77_compress(bytes(nclr_buf)), lz77_compress(bytes(ncer_buf))


def convert_o1_hk_to_o2_hk(
    o1_ncgr_raw: bytes,
    o1_nclr_raw: bytes,
    o1_ncer_raw: bytes,
    o2_tpl_ncgr_raw: bytes,
    o2_tpl_nclr_raw: bytes,
    o2_tpl_nscr_raw: bytes,
) -> tuple[bytes, bytes, bytes]:
    """Convert O1 hk/sXX sprite portrait into O2 hk/OSXX 256x512 4bpp BG (NCGR_, NCLR_, NSCR_)."""
    cw, ch, px_ci, px_pal, hk_cols = _render_o1_hk_indexed_cell0(o1_ncgr_raw, o1_nclr_raw, o1_ncer_raw)

    # Frame cleanly on 256x192 top visible area of 256x512 BG, bottom-aligned at y=192, centered at x=128.
    # Clamp to 140x100 at <=1.0x so portraits stay below Rank (y=40) and Score (y=80) without overlapping UI.
    scale = min(140.0 / cw, 100.0 / ch, 1.0)
    dw = max(8, int(round(cw * scale)))
    dh = max(8, int(round(ch * scale)))
    dst_x0 = max(4, min(256 - dw - 4, 128 - dw // 2))
    dst_y0 = 192 - dh  # bottom-aligned at y=191 (tile row 23)

    canvas_ci = bytearray(256 * 192)
    canvas_pal = bytearray(256 * 192)
    for dy in range(dh):
        sy = min(ch - 1, int(dy / scale))
        for dx in range(dw):
            sx = min(cw - 1, int(dx / scale))
            ci = px_ci[sy * cw + sx]
            if ci != 0:
                canvas_ci[(dst_y0 + dy) * 256 + (dst_x0 + dx)] = ci
                canvas_pal[(dst_y0 + dy) * 256 + (dst_x0 + dx)] = px_pal[sy * cw + sx]

    # Build deduplicated 4bpp tile pool (tile 0 = transparent) + 32x64 NSCR entries
    tile_map: dict[bytes, int] = {b"\x00" * 32: 0}
    tile_list: list[bytes] = [b"\x00" * 32]
    scr_entries = [0] * (32 * 64)
    remap_cache: dict[tuple[int, int, int], int] = {}
    allowed_pal_indices = list(range(1, 16))

    for ty in range(24):  # 24 * 8 = 192px visible height
        for tx in range(32):
            pal_counts: dict[int, int] = {}
            for py in range(8):
                row_off = (ty * 8 + py) * 256 + tx * 8
                for px in range(8):
                    ci = canvas_ci[row_off + px]
                    if ci != 0:
                        p = canvas_pal[row_off + px]
                        pal_counts[p] = pal_counts.get(p, 0) + 1
            if not pal_counts:
                scr_entries[ty * 32 + tx] = 0
                continue
            dom_pal = max(pal_counts.items(), key=lambda kv: kv[1])[0]
            dom_pal_cols = hk_cols[dom_pal * 16 : dom_pal * 16 + 16]
            tb = bytearray(32)
            for py in range(8):
                row_off = (ty * 8 + py) * 256 + tx * 8
                for px in range(8):
                    ci = canvas_ci[row_off + px]
                    if ci != 0:
                        p = canvas_pal[row_off + px]
                        if p != dom_pal:
                            key = (p, ci, dom_pal)
                            mapped = remap_cache.get(key)
                            if mapped is None:
                                r, g, b = bgr555_to_rgb(hk_cols[p * 16 + ci])
                                mapped = _nearest_pal_index(r, g, b, dom_pal_cols, allowed_pal_indices)
                                remap_cache[key] = mapped
                            ci = mapped
                        b_off = py * 4 + (px >> 1)
                        if px & 1:
                            tb[b_off] |= (ci & 0xF) << 4
                        else:
                            tb[b_off] |= ci & 0xF
            t_bytes = bytes(tb)
            tid = tile_map.get(t_bytes)
            if tid is None:
                tid = len(tile_list)
                tile_map[t_bytes] = tid
                tile_list.append(t_bytes)
            scr_entries[ty * 32 + tx] = (tid & 0x3FF) | ((dom_pal & 0xF) << 12)

    # Pad tiles to multiple of 32 tiles (full rows of tx=32) for clean O2 RAHC header
    n_tiles = len(tile_list)
    ty_rows = max(1, (n_tiles + 31) // 32)
    while len(tile_list) < ty_rows * 32:
        tile_list.append(b"\x00" * 32)
    tile_blob = b"".join(tile_list)

    # Patch O2 template NCGR (RAHC: +4 sz, +8 ty, +10 tx, +24 data_sz, +28 data_off)
    cg_tpl = bytearray(decompress_auto(o2_tpl_ncgr_raw))
    cpos = cg_tpl.find(b"RAHC")
    _, _, _, _, _, _, coff = struct.unpack_from("<HHIIIII", cg_tpl, cpos + 8)
    data_start = cpos + 8 + coff
    new_rahc_sz = (data_start - cpos) + len(tile_blob)
    struct.pack_into("<I", cg_tpl, cpos + 4, new_rahc_sz)
    struct.pack_into("<HH", cg_tpl, cpos + 8, ty_rows, 32)
    struct.pack_into("<I", cg_tpl, cpos + 24, len(tile_blob))
    cg_out = bytes(cg_tpl[:data_start]) + tile_blob
    # Update total NCGR file size in RGCN header (+8)
    cg_buf = bytearray(cg_out)
    struct.pack_into("<I", cg_buf, 8, len(cg_buf))

    # Reuse O1 NCLR (palettes 0..13) + preserve O2 result BG palettes 14..15
    cl_buf = bytearray(decompress_auto(o1_nclr_raw))
    cl2 = decompress_auto(o2_tpl_nclr_raw)
    tpos1 = cl_buf.find(b"TTLP")
    tpos2 = cl2.find(b"TTLP")
    poff1 = struct.unpack_from("<I", cl_buf, tpos1 + 20)[0]
    poff2 = struct.unpack_from("<I", cl2, tpos2 + 20)[0]
    pal_base = tpos1 + 8 + poff1
    cl_buf[pal_base + 14 * 32 : pal_base + 16 * 32] = cl2[
        tpos2 + 8 + poff2 + 14 * 32 : tpos2 + 8 + poff2 + 16 * 32
    ]
    for p in range(14):
        struct.pack_into("<H", cl_buf, pal_base + p * 32, 0x0000)
    cl_dec = bytes(cl_buf)

    # Patch O2 template NSCR (keep exact 256x512 NRCS structure)
    sc_buf = bytearray(decompress_auto(o2_tpl_nscr_raw))
    spos = sc_buf.find(b"NRCS")
    ssz = struct.unpack_from("<I", sc_buf, spos + 16)[0]
    assert ssz == len(scr_entries) * 2
    for i, val in enumerate(scr_entries):
        struct.pack_into("<H", sc_buf, spos + 20 + i * 2, val)

    return lz77_compress(bytes(cg_buf)), lz77_compress(cl_dec), lz77_compress(bytes(sc_buf))


def patch_hiscr_char(
    ntft_raw: bytes,
    ntfp_raw: bytes,
    r1_hk_assets: dict[int, tuple[bytes, bytes, bytes]],
) -> bytes:
    """
    Patch O2 data/3d/menu/hiscr_char.ntft_ (512x128 8bpp).

    Top 2 rows x 10 cols of 40x44 face cells:
      - Cells 0..9: y=0..43, x=col*40 .. (col+1)*40-1 (stages 1..10)
      - Cells 10..14: y=44..87, x=col*40 .. (col+1)*40-1 (stages 11..15)
      - Cells 15..19 (OS15B, OSB01..03, '?') and buttons at y>=88 are preserved verbatim.
    """
    w, h, idx, cols = decode_ntft(ntft_raw, ntfp_raw, 512)
    assert (w, h) == (512, 128)
    allowed = list(range(1, len(cols)))
    # Precompute decoded RGB for palette once
    pal_rgb = [bgr555_to_rgb(c) for c in cols]

    def nearest_8bpp(r: int, g: int, b: int) -> int:
        best_i = 1
        best_d = 10**12
        for ci in allowed:
            pr, pg, pb = pal_rgb[ci]
            d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
            if d < best_d:
                best_d = d
                best_i = ci
        return best_i

    rgb_cache: dict[tuple[int, int, int], int] = {}

    for st, (ncgr_raw, nclr_raw, ncer_raw) in sorted(r1_hk_assets.items()):
        cw, ch, px_ci, px_pal, hk_cols = _render_o1_hk_indexed_cell0(ncgr_raw, nclr_raw, ncer_raw)
        # Stage 15 (Earth hemisphere): preserve full 100% height; s01..s14 crop top ~78% face area.
        crop_h = ch if st == 15 else min(ch, max(32, int(ch * 0.78)))
        nxs = [x for y in range(crop_h) for x in range(cw) if px_ci[y * cw + x] != 0]
        nys = [y for y in range(crop_h) for x in range(cw) if px_ci[y * cw + x] != 0]
        x0, x1 = min(nxs), max(nxs) + 1
        y0, y1 = min(nys), max(nys) + 1
        sw, sh = x1 - x0, y1 - y0

        cell_idx = st - 1
        col = cell_idx % 10
        row = cell_idx // 10
        cx0 = col * 40
        cy0 = row * 44
        # Clear cell 40x44
        for py in range(44):
            for px in range(40):
                idx[(cy0 + py) * w + (cx0 + px)] = 0

        # Fit into 36x40 inside the 40x44 cell (s15 Earth uses 38x40 to preserve >= 19px height)
        tw, th = _fit_size(sw, sh, 38 if st == 15 else 36, 40)
        ox = cx0 + (40 - tw) // 2
        if st == 15:
            # Vertically center inside Row 1 O2 valid region y=42..76
            oy = (42 + 76 - th) // 2
        else:
            oy = cy0 + (44 - th) // 2

        for dy in range(th):
            sy0 = y0 + int(dy * sh / th)
            sy1 = max(sy0 + 1, y0 + int((dy + 1) * sh / th))
            for dx in range(tw):
                sx0 = x0 + int(dx * sw / tw)
                sx1 = max(sx0 + 1, x0 + int((dx + 1) * sw / tw))
                # Box-average opaque pixels in source block
                sr = sg = sb = cnt = 0
                tot = (sy1 - sy0) * (sx1 - sx0)
                for sy in range(sy0, min(y1, sy1)):
                    for sx in range(sx0, min(x1, sx1)):
                        ci = px_ci[sy * cw + sx]
                        if ci != 0:
                            pal = px_pal[sy * cw + sx]
                            r, g, b = bgr555_to_rgb(hk_cols[pal * 16 + ci])
                            sr += r
                            sg += g
                            sb += b
                            cnt += 1
                if cnt * 2 >= tot and cnt > 0:
                    key = (sr // cnt >> 2, sg // cnt >> 2, sb // cnt >> 2)
                    q = rgb_cache.get(key)
                    if q is None:
                        q = nearest_8bpp(sr // cnt, sg // cnt, sb // cnt)
                        rgb_cache[key] = q
                    idx[(oy + dy) * w + (ox + dx)] = q

    return lz77_compress(encode_ntft(idx, 8))


O1_GAMEPLAY_DIRECT_FILES: tuple[tuple[str, int], ...] = (
    ("data/3d/marker.ntft_", 16384),
    ("data/3d/marker_b.ntfp_", 32),
    ("data/3d/marker_g.ntfp_", 32),
    ("data/3d/marker_gs.ntfp_", 32),
    ("data/3d/marker_r.ntfp_", 32),
    ("data/3d/marker_y.ntfp_", 32),
    ("data/3d/hyouka.ntft_", 8192),
    ("data/3d/hyouka.ntfp_", 32),
    ("data/3d/hyouka_g.ntfp_", 32),
    ("data/3d/glow3d.ntft_", 8192),
    ("data/3d/glow3d.ntfp_", 32),
    ("data/3d/glow3d_g.ntfp_", 32),
    ("data/3d/bg_fire.ntft_", 4096),
    ("data/3d/bg_fire.ntfp_", 32),
)

O1_GAMEPLAY_SHIFTED_TEXTURES: tuple[tuple[str, int, int, int, int, int], ...] = (
    ("data/3d/combo_num", 4096, 256, 32, 0, 1),
    ("data/3d/ren", 512, 32, 32, 1, 6),
)

O1_GAMEPLAY_UPCONVERT_4TO8_TEXTURES: tuple[tuple[str, int, int], ...] = (
    ("data/3d/cbf20", 16384, 32),
    ("data/3d/cbf21", 16384, 32),
    ("data/3d/cbf22", 16384, 32),
    ("data/3d/cbf23", 16384, 32),
)

O1J_3D_HUD_SHA256: dict[str, str] = {
    "data/3d/osu_text": "9c263742a914316e68a1e12b61f67fef055303fe25af447be461221c224d5d3a",
    "data/3d/achieve": "6b5c76323544dd6b917f1b2192a9b3e99eb460535cc6304f2e517957f917fd93",
    "data/3d/hk/kiai_graph": "1f2f466b92daf1261fd6bdab39b8b6fb7a6d69a3219cf11a6769046c054def98",
    "data/3d/text_mawase": "537c7084edc894da67297c7e2f12146e3e3d6ef85b4349a98661db55e5011099",
    "data/3d/touch_s": "071cdf431e275249cd88e64504e3f68ba01e97da747ddd590bca17d8360b9e0c",
    "data/2d/if/score_num": "d60fd5d952dfdf6158d894fe36d0ba8bb6f0f4e1ebd4f530d20a5d6386a2d507",
}


def shift_4bpp_ntft(ntft_dec: bytes, w: int, h: int, dx: int, dy: int) -> bytes:
    """Shift non-zero 4bpp .ntft_ pixels by (dx, dy), filling vacated pixels with index 0."""
    assert len(ntft_dec) * 2 == w * h, f"Unexpected 4bpp size {len(ntft_dec)} for {w}x{h}"
    dst = bytearray(w * h)
    for y in range(h):
        ny = y + dy
        if not (0 <= ny < h):
            continue
        row_off = y * w
        dst_row = ny * w
        for x in range(w):
            nx = x + dx
            if not (0 <= nx < w):
                continue
            i = row_off + x
            b = ntft_dec[i >> 1]
            ci = (b >> 4) if (i & 1) else (b & 0xF)
            if ci != 0:
                dst[dst_row + nx] = ci
    return encode_ntft(dst, 4)


def upconvert_4bpp_to_8bpp_ntft(ntft_4bpp: bytes) -> bytes:
    """Losslessly expand NDS 4bpp .ntft_ (low nibble first) to 8bpp .ntft_."""
    out = bytearray(len(ntft_4bpp) * 2)
    for i, b in enumerate(ntft_4bpp):
        out[i * 2] = b & 0x0F
        out[i * 2 + 1] = (b >> 4) & 0x0F
    return bytes(out)


def patch_o1_gameplay_textures(
    r1_files: dict[str, bytes],
    r2_files: dict[str, bytes],
) -> list[str]:
    """Port O1 in-game 3D note, combo, cut-in, fire, and judgment textures onto O2 (JP/KR shared)."""
    for path, exp_len in O1_GAMEPLAY_DIRECT_FILES:
        o1_dec = decompress_auto(r1_files[path])
        o2_dec = decompress_auto(r2_files[path])
        assert len(o1_dec) == exp_len, f"{path}: expected {exp_len} B, got {len(o1_dec)}"
        assert len(o1_dec) <= len(o2_dec), f"{path}: O1 {len(o1_dec)} B > O2 {len(o2_dec)} B"
        r2_files[path] = lz77_compress(o1_dec)

    for base, exp_tf_len, w, h, dx, dy in O1_GAMEPLAY_SHIFTED_TEXTURES:
        tf_path = f"{base}.ntft_"
        pf_path = f"{base}.ntfp_"
        o1_tf = decompress_auto(r1_files[tf_path])
        o2_tf = decompress_auto(r2_files[tf_path])
        o1_pf = decompress_auto(r1_files[pf_path])
        o2_pf = decompress_auto(r2_files[pf_path])
        assert len(o1_tf) == exp_tf_len, f"{tf_path}: expected {exp_tf_len} B, got {len(o1_tf)}"
        assert len(o1_tf) <= len(o2_tf), f"{tf_path}: O1 {len(o1_tf)} B > O2 {len(o2_tf)} B"
        assert len(o1_pf) == 32, f"{pf_path}: expected 32 B, got {len(o1_pf)}"
        assert len(o1_pf) <= len(o2_pf), f"{pf_path}: O1 {len(o1_pf)} B > O2 {len(o2_pf)} B"
        shifted = shift_4bpp_ntft(o1_tf, w, h, dx, dy)
        assert len(shifted) == exp_tf_len
        r2_files[tf_path] = lz77_compress(shifted)
        r2_files[pf_path] = lz77_compress(o1_pf)

    for base, exp_o1_tf_len, exp_o1_pf_len in O1_GAMEPLAY_UPCONVERT_4TO8_TEXTURES:
        tf_path = f"{base}.ntft_"
        pf_path = f"{base}.ntfp_"
        o1_tf = decompress_auto(r1_files[tf_path])
        o2_tf = decompress_auto(r2_files[tf_path])
        o1_pf = decompress_auto(r1_files[pf_path])
        o2_pf = decompress_auto(r2_files[pf_path])
        assert len(o1_tf) == exp_o1_tf_len, f"{tf_path}: expected {exp_o1_tf_len} B O1, got {len(o1_tf)}"
        assert len(o1_pf) == exp_o1_pf_len, f"{pf_path}: expected {exp_o1_pf_len} B O1, got {len(o1_pf)}"
        up_tf = upconvert_4bpp_to_8bpp_ntft(o1_tf)
        up_pf = o1_pf + b"\x00" * (512 - len(o1_pf))
        assert len(up_tf) == len(o2_tf) == exp_o1_tf_len * 2, f"{tf_path}: upconverted size mismatch"
        assert len(up_pf) == len(o2_pf) == 512, f"{pf_path}: padded palette size mismatch"
        r2_files[tf_path] = lz77_compress(up_tf)
        r2_files[pf_path] = lz77_compress(up_pf)

    return [
        "data/3d/marker",
        "data/3d/hyouka",
        "data/3d/glow3d",
        "data/3d/bg_fire",
        "data/3d/combo_num",
        "data/3d/ren",
        "data/3d/cbf20..23",
    ]


def pad_o1_kiai_graph_ntft(o1_ntft_dec: bytes) -> bytes:
    """Pad O1 128x16 4bpp kiai_graph.ntft_ (1,024 B) to O2 128x32 4bpp (2,048 B) with bottom zeros."""
    if len(o1_ntft_dec) != 1024:
        raise ValueError(f"Expected 1024 B O1 kiai_graph.ntft_, got {len(o1_ntft_dec)} B")
    return o1_ntft_dec + b"\x00" * 1024


def pad_o1_text_mawase_ntft(o1_ntft_dec: bytes) -> bytes:
    """Pad O1 64x32 4bpp text_mawase.ntft_ (1,024 B) to O2 128x32 4bpp (2,048 B) with right zeros per row."""
    if len(o1_ntft_dec) != 1024:
        raise ValueError(f"Expected 1024 B O1 text_mawase.ntft_, got {len(o1_ntft_dec)} B")
    out = bytearray(2048)
    for y in range(32):
        out[y * 64 : y * 64 + 32] = o1_ntft_dec[y * 32 : y * 32 + 32]
    return bytes(out)


_SKIP_TEXT_BITMAP: tuple[str, ...] = (
    ".###.#..#.###.###.",
    "#....#.#...#..#..#",
    ".##..##....#..###.",
    "...#.#.#...#..#...",
    "###..#..#.###.#...",
)


def build_o1_touch_s_frames(o2_ntft_dec: bytes) -> tuple[list[list[int]], list[list[int]]]:
    """Build two 24x24 KR skip frames in O2 palette (0..3) from O2 touch_s.ntft_ (64x32 2bpp, 512 B).

    Preserves O2 Frame 0/1 bottom arrow pixels 100% verbatim (including the top tip white outline '3'
    at Frame 0 row 9 x=14..17 and Frame 1 row 10 x=13..16), clears O2 top Japanese text, and
    composites the crisp 18x5 red "SKIP" bitmap at ny=2..6 with a 1px 4-neighbor white outline (3)
    spanning ny=1..7, leaving a clean transparent gap (ny=8) above the arrow tip.
    """
    if len(o2_ntft_dec) != 512:
        raise ValueError(f"Expected 512 B O2 touch_s.ntft_, got {len(o2_ntft_dec)} B")
    text_x0 = (24 - len(_SKIP_TEXT_BITMAP[0])) // 2
    text_y0 = 2
    # (dst_x0_in_64x32, arrow_body_y0, tip_outline_y, tip_outline_x_range)
    frame_specs = (
        (0, 10, 9, range(14, 18)),
        (24, 11, 10, range(13, 17)),
    )
    frames: list[list[list[int]]] = []
    for x0, arrow_y0, tip_y, tip_xs in frame_specs:
        out = [[0] * 24 for _ in range(24)]
        # 1. Preserve O2 bottom arrow verbatim (rows arrow_y0..23 + top tip white outline)
        for y in range(arrow_y0, 24):
            for x in range(24):
                i = y * 64 + (x0 + x)
                out[y][x] = (o2_ntft_dec[i >> 2] >> ((i & 3) * 2)) & 3
        for x in tip_xs:
            i = tip_y * 64 + (x0 + x)
            out[tip_y][x] = (o2_ntft_dec[i >> 2] >> ((i & 3) * 2)) & 3

        # 2. Composite crisp red "SKIP" (1) + 1px 4-neighbor white outline (3) in ny=1..7
        text_mask = [[0] * 24 for _ in range(24)]
        for ty, row in enumerate(_SKIP_TEXT_BITMAP):
            for tx, ch in enumerate(row):
                if ch == "#":
                    text_mask[text_y0 + ty][text_x0 + tx] = 1
        for y in range(24):
            for x in range(24):
                if text_mask[y][x] != 0:
                    out[y][x] = 1
                elif (
                    (x > 0 and text_mask[y][x - 1] != 0)
                    or (x < 23 and text_mask[y][x + 1] != 0)
                    or (y > 0 and text_mask[y - 1][x] != 0)
                    or (y < 23 and text_mask[y + 1][x] != 0)
                ):
                    out[y][x] = 3
        frames.append(out)
    return frames[0], frames[1]


def repack_o1_touch_s_ntft(o2_ntft_dec: bytes) -> bytes:
    """Repack KR skip frames (O2 arrow + SKIP) into O2 touch_s.ntft_ (64x32 2bpp, 512 B)."""
    f0, f1 = build_o1_touch_s_frames(o2_ntft_dec)
    out = bytearray(512)
    for frame, dst_x0 in ((f0, 0), (f1, 24)):
        for y in range(24):
            for x in range(24):
                v = frame[y][x] & 3
                if v:
                    i = y * 64 + (dst_x0 + x)
                    out[i >> 2] |= v << ((i & 3) * 2)
    return bytes(out)


def repack_o1_skipbtn_ncgr(o2_ntft_dec: bytes, o2_ncgr_dec: bytes) -> bytes:
    """Repack KR skip 2 frames into O2 data/2d/if/skipbtn.NCGR_ (688 B, 4bpp 20 tiles)."""
    if len(o2_ncgr_dec) != 688:
        raise ValueError(f"Expected 688 B O2 skipbtn.NCGR_, got {len(o2_ncgr_dec)} B")
    f0, f1 = build_o1_touch_s_frames(o2_ntft_dec)
    tiles = bytearray(20 * 32)
    # skipbtn.NCER_ OAM layout per cell (1D 64B boundary, 10 tiles per cell):
    # OAM0 (0,0) 16x16 -> tiles +0..+3, OAM1 (16,0) 8x16 -> +4..+5,
    # OAM2 (0,16) 16x8 -> +6..+7, OAM3 (16,16) 8x8 -> +8, tile +9 unused (0)
    oam_layout = (
        (0, 0, 2, 2, 0),
        (16, 0, 1, 2, 4),
        (0, 16, 2, 1, 6),
        (16, 16, 1, 1, 8),
    )
    for cell_idx, frame in enumerate((f0, f1)):
        base_tile = cell_idx * 10
        for ox, oy, tw, th, t_off in oam_layout:
            for ty in range(th):
                for tx in range(tw):
                    tile_dst = (base_tile + t_off + ty * tw + tx) * 32
                    for py in range(8):
                        row = frame[oy + ty * 8 + py]
                        row_dst = tile_dst + py * 4
                        for px in range(0, 8, 2):
                            p0 = row[ox + tx * 8 + px] & 0x3
                            p1 = row[ox + tx * 8 + px + 1] & 0x3
                            tiles[row_dst + (px >> 1)] = p0 | (p1 << 4)
    return o2_ncgr_dec[:48] + bytes(tiles)


def _remap_4bpp_tiles(tiles: bytes, remap: dict[int, int]) -> bytes:
    """Remap 4bpp pixel nibbles according to remap dict."""
    out = bytearray(len(tiles))
    for i, b in enumerate(tiles):
        lo = remap[b & 0xF]
        hi = remap[(b >> 4) & 0xF]
        out[i] = (lo & 0xF) | ((hi & 0xF) << 4)
    return bytes(out)


def _extract_ncgr_data_offset(ncgr_dec: bytes) -> tuple[int, int]:
    pos = ncgr_dec.find(b"RAHC")
    assert pos >= 0, "Missing CHAR/RAHC in NCGR"
    dsz, doff = struct.unpack_from("<II", ncgr_dec, pos + 24)
    return pos + 8 + doff, dsz


def _decode_4bpp_tiles_rect(raw: bytes, start_tile: int, w: int, h: int) -> list[list[int]]:
    """Decode a w x h 4bpp 1D-tiled sprite (w, h multiples of 8) into a 2D pixel grid."""
    tw, th = w // 8, h // 8
    grid = [[0] * w for _ in range(h)]
    for ty in range(th):
        for tx in range(tw):
            t_off = (start_tile + ty * tw + tx) * 32
            for py in range(8):
                row = grid[ty * 8 + py]
                r_off = t_off + py * 4
                for px in range(0, 8, 2):
                    b = raw[r_off + (px >> 1)]
                    row[tx * 8 + px] = b & 0xF
                    row[tx * 8 + px + 1] = (b >> 4) & 0xF
    return grid


def _encode_4bpp_tiles_rect(grid: list[list[int]], w: int, h: int) -> bytes:
    """Encode a w x h 2D 4bpp pixel grid into 1D-tiled 4bpp tile bytes."""
    tw, th = w // 8, h // 8
    out = bytearray(tw * th * 32)
    for ty in range(th):
        for tx in range(tw):
            t_off = (ty * tw + tx) * 32
            for py in range(8):
                row = grid[ty * 8 + py]
                r_off = t_off + py * 4
                for px in range(0, 8, 2):
                    p0 = row[tx * 8 + px] & 0xF
                    p1 = row[tx * 8 + px + 1] & 0xF
                    out[r_off + (px >> 1)] = p0 | (p1 << 4)
    return bytes(out)


def _extract_nclr_pal_offset(nclr_dec: bytes) -> tuple[int, int]:
    pos = nclr_dec.find(b"TTLP")
    assert pos >= 0, "Missing PLTT/TTLP in NCLR"
    psz, poff = struct.unpack_from("<II", nclr_dec, pos + 16)
    return pos + 8 + poff, psz


SKIPBTN_SLOT13_COLORS = (0x03E0, 0x001F, 0x031F, 0x7FFF)


def merge_o1_score_num_nclr(o1_nclr_dec: bytes, o2_nclr_dec: bytes) -> bytes:
    """Merge O1 score_num Bank 15 gradient (idx 12..15) onto O2 score_num/glow NCLR.

    Also synchronizes unused slot 13 (col 0..3) to skipbtn palette [0x03E0, 0x001F, 0x031F, 0x7FFF]
    while preserving O2 Banks 0..12, Bank 14 (glow), and Bank 15 indices 0..11 losslessly.
    """
    p1_off, p1_sz = _extract_nclr_pal_offset(o1_nclr_dec)
    p2_off, p2_sz = _extract_nclr_pal_offset(o2_nclr_dec)
    assert p1_sz >= 512 and p2_sz >= 512, f"Expected 256-color NCLR, got {p1_sz}/{p2_sz} B"
    out = bytearray(o2_nclr_dec)
    # Slot 13 col 0..3 = skipbtn palette protection
    struct.pack_into("<4H", out, p2_off + 13 * 32, *SKIPBTN_SLOT13_COLORS)
    # Bank 15 idx 12..15 = byte offset 15*32 + 12*2 = 504..512
    out[p2_off + 15 * 32 + 12 * 2 : p2_off + 16 * 32] = o1_nclr_dec[
        p1_off + 15 * 32 + 12 * 2 : p1_off + 16 * 32
    ]
    return bytes(out)


def normalize_obj_m_skipbtn_slot(r2_files: dict[str, bytes]) -> int:
    """Normalize slot 13 (col 0..3) of all data/2d/mv/**/obj_m.NCLR_ (48 files) to skipbtn palette."""
    targets = sorted(k for k in r2_files if k.startswith("data/2d/mv/") and k.endswith("/obj_m.NCLR_"))
    assert len(targets) == 48, f"Expected 48 obj_m.NCLR_ files, got {len(targets)}"
    for k in targets:
        cer_k = k[:-5] + "NCER_"
        if cer_k in r2_files:
            cer = decompress_auto(r2_files[cer_k])
            cpos = cer.find(b"KBEC")
            assert cpos >= 0, f"Missing KBEC in {cer_k}"
            ncells, ctype, boff = struct.unpack_from("<HHI", cer, cpos + 8)
            base = cpos + 8 + boff
            stride = 16 if ctype == 1 else 8
            oam_base = base + ncells * stride
            for ci in range(ncells):
                noam, _, oam_off = struct.unpack_from("<HHI", cer, base + ci * stride)
                for oi in range(noam):
                    a2 = struct.unpack_from("<H", cer, oam_base + oam_off + oi * 6 + 4)[0]
                    pal = a2 >> 12
                    assert pal <= 6, f"{cer_k} cell {ci} oam {oi} uses pal {pal} > 6"
        dec = bytearray(decompress_auto(r2_files[k]))
        p_off, p_sz = _extract_nclr_pal_offset(dec)
        assert p_sz >= 512, f"{k} PLTT too small: {p_sz}"
        struct.pack_into("<4H", dec, p_off + 13 * 32, *SKIPBTN_SLOT13_COLORS)
        r2_files[k] = lz77_compress(bytes(dec))
    return len(targets)


def repack_o1_score_num_ncgr(o1_ncgr_dec: bytes, o2_ncgr_dec: bytes) -> bytes:
    """Port full O1 score_num.NCGR_ (digits 0..9 + JP/KR Cell 11 label) onto O2 50-tile layout.

    Remaps O1 black idx 11 -> idx 1 (shared black) so O2 Bank 15 idx 7 & 11 remain intact for glow Cell 0.
    - Cell 1 (0): O1 tid=0 (tiles 0..3) -> O2 tid=0 (tiles 0..3)
    - Cell 2 (1): O1 tid=2 (8x16, x=+3) -> O2 tid=2 (16x16 padded at x=+3, tiles 4..7)
    - Cells 3..10 (2..9): O1 tid=3..17 (tiles 6..37) -> O2 tid=4..18 (tiles 8..39)
    - Cell 11 (Label): O1 tid=19 (32x16, tiles 38..45) shifted dx=+2 -> O2 tid=20 (tiles 40..47);
      O2 tid=24 (tiles 48..49) cleared to 0x00.
    """
    o1_off, o1_sz = _extract_ncgr_data_offset(o1_ncgr_dec)
    o2_off, o2_sz = _extract_ncgr_data_offset(o2_ncgr_dec)
    assert o1_sz >= 46 * 32, f"O1 score_num.NCGR_ too small: {o1_sz}"
    assert o2_sz >= 50 * 32, f"O2 score_num.NCGR_ too small: {o2_sz}"

    remap = {i: (1 if i == 11 else i) for i in range(16)}
    o1_remapped = _remap_4bpp_tiles(o1_ncgr_dec[o1_off : o1_off + 46 * 32], remap)

    out = bytearray(o2_ncgr_dec)
    # Cell 1 (0): tiles 0..3 -> tiles 0..3
    out[o2_off + 0 * 32 : o2_off + 4 * 32] = o1_remapped[0 * 32 : 4 * 32]

    # Cell 2 (1): O1 8x16 (tiles 4..5) -> O2 16x16 (tiles 4..7) padded at x=+3
    d1_src = _decode_4bpp_tiles_rect(o1_remapped, 4, 8, 16)
    d1_dst = [[0] * 16 for _ in range(16)]
    for y in range(16):
        for x in range(8):
            d1_dst[y][x + 3] = d1_src[y][x]
    out[o2_off + 4 * 32 : o2_off + 8 * 32] = _encode_4bpp_tiles_rect(d1_dst, 16, 16)

    # Cells 3..10 (2..9): O1 tiles 6..37 -> O2 tiles 8..39
    out[o2_off + 8 * 32 : o2_off + 40 * 32] = o1_remapped[6 * 32 : 38 * 32]

    # Cell 11 (Label): O1 32x16 (tiles 38..45) shifted dx=+2 -> O2 tiles 40..47; tiles 48..49 cleared
    lbl_src = _decode_4bpp_tiles_rect(o1_remapped, 38, 32, 16)
    lbl_dst = [[0] * 32 for _ in range(16)]
    for y in range(16):
        for x in range(30):
            lbl_dst[y][x + 2] = lbl_src[y][x]
    out[o2_off + 40 * 32 : o2_off + 48 * 32] = _encode_4bpp_tiles_rect(lbl_dst, 32, 16)
    out[o2_off + 48 * 32 : o2_off + 50 * 32] = b"\x00" * 64
    return bytes(out)


def repack_o1_scorenum_ntft(o1_ntft_dec: bytes) -> bytes:
    """Repack O1 256x32 4bpp scorenum.ntft_ 'Bonus' (x=209..246, y=0..12) into O2 128x32 (x=0..76, y=3..21)."""
    assert len(o1_ntft_dec) == 4096, f"Expected 4096 B O1 scorenum.ntft_, got {len(o1_ntft_dec)}"
    sx0, sx1, sy0, sy1 = 209, 247, 0, 13  # 38x13
    sw, sh = sx1 - sx0, sy1 - sy0
    th = 19  # O2 y=3..21
    tw = round(sw * th / sh)  # 56, fits cleanly inside O2 x=0..76 (width 77)
    ox = (77 - tw) // 2  # 10
    oy = 3

    dst = bytearray(128 * 32)
    for dy in range(th):
        sy = sy0 + int(dy * sh / th)
        src_row = sy * 256
        dst_row = (oy + dy) * 128 + ox
        for dx in range(tw):
            sx = sx0 + int(dx * sw / tw)
            i = src_row + sx
            b = o1_ntft_dec[i >> 1]
            dst[dst_row + dx] = (b >> 4) if (i & 1) else (b & 0xF)
    return encode_ntft(dst, 4)


def patch_o1_stgsel_nclr(
    o1_sn_nclr_dec: bytes,
    o2_st_nclr_dec: bytes,
) -> bytes:
    """Replace stgsel_stginfo.NCLR_ Bank 0 <- O1 score_num Bank 15 (preserving O2 Bank 1..15 incl. Bank 5)."""
    p_sn_off, p_sn_sz = _extract_nclr_pal_offset(o1_sn_nclr_dec)
    p_o2_off, p_o2_sz = _extract_nclr_pal_offset(o2_st_nclr_dec)
    assert p_sn_sz >= 512 and p_o2_sz >= 512
    out = bytearray(o2_st_nclr_dec)
    out[p_o2_off + 0 * 32 : p_o2_off + 1 * 32] = o1_sn_nclr_dec[p_sn_off + 15 * 32 : p_sn_off + 16 * 32]
    return bytes(out)


def patch_o1_stgsel_stginfo_digits_ncgr(o1_sn_ncgr_dec: bytes, o2_st_ncgr_dec: bytes) -> bytes:
    """Port O1 score_num digits 0..9 (tiles 0..37) 1:1 onto stgsel_stginfo.NCGR_ tiles 0..37."""
    o1_off, o1_sz = _extract_ncgr_data_offset(o1_sn_ncgr_dec)
    o2_off, o2_sz = _extract_ncgr_data_offset(o2_st_ncgr_dec)
    assert o1_sz >= 38 * 32 and o2_sz >= 38 * 32
    out = bytearray(o2_st_ncgr_dec)
    out[o2_off : o2_off + 38 * 32] = o1_sn_ncgr_dec[o1_off : o1_off + 38 * 32]
    return bytes(out)


def patch_o1_number_fonts(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> list[str]:
    """Port O1 number fonts onto O2 (JP/KR shared):

    1. data/2d/if/score_num.{NCGR_,NCLR_} + data/2d/if/glow.NCLR_ (Bank 15 safe merge)
    2. data/3d/scorenum.{ntft_,ntfp_} (O1 Bonus glyph scaled into O2 128x32 + O1 palette)
    3. data/2d/menu/stgsel_stginfo.{NCGR_,NCLR_} (Bank 0 & digits 0..9; O2 Bank 5 & stgsel_clrnum.NCGR_ kept)
    """
    # 1. if/score_num + if/glow.NCLR_ sync
    o1_sn_ncgr = decompress_auto(r1_files["data/2d/if/score_num.NCGR_"])
    o1_sn_nclr = decompress_auto(r1_files["data/2d/if/score_num.NCLR_"])
    o2_sn_ncgr = decompress_auto(r2_files["data/2d/if/score_num.NCGR_"])
    o2_sn_nclr = decompress_auto(r2_files["data/2d/if/score_num.NCLR_"])

    merged_sn_nclr = lz77_compress(merge_o1_score_num_nclr(o1_sn_nclr, o2_sn_nclr))
    r2_files["data/2d/if/score_num.NCLR_"] = merged_sn_nclr
    r2_files["data/2d/if/glow.NCLR_"] = merged_sn_nclr
    r2_files["data/2d/if/score_num.NCGR_"] = lz77_compress(repack_o1_score_num_ncgr(o1_sn_ncgr, o2_sn_ncgr))

    # 2. 3D scorenum (Bonus)
    o1_sc3d_tf = decompress_auto(r1_files["data/3d/scorenum.ntft_"])
    o1_sc3d_pf = decompress_auto(r1_files["data/3d/scorenum.ntfp_"])
    assert len(o1_sc3d_pf) == 32, f"O1 scorenum.ntfp_: expected 32 B, got {len(o1_sc3d_pf)}"
    r2_files["data/3d/scorenum.ntft_"] = lz77_compress(repack_o1_scorenum_ntft(o1_sc3d_tf))
    r2_files["data/3d/scorenum.ntfp_"] = lz77_compress(o1_sc3d_pf)

    # 3. stgsel_stginfo (Bank 0 + digits 0..9; O2 Bank 5 & stgsel_clrnum.NCGR_ kept)
    o2_st_ncgr = decompress_auto(r2_files["data/2d/menu/stgsel_stginfo.NCGR_"])
    o2_st_nclr = decompress_auto(r2_files["data/2d/menu/stgsel_stginfo.NCLR_"])

    r2_files["data/2d/menu/stgsel_stginfo.NCLR_"] = lz77_compress(
        patch_o1_stgsel_nclr(o1_sn_nclr, o2_st_nclr)
    )
    r2_files["data/2d/menu/stgsel_stginfo.NCGR_"] = lz77_compress(
        patch_o1_stgsel_stginfo_digits_ncgr(o1_sn_ncgr, o2_st_ncgr)
    )

    return [
        "data/2d/if/score_num",
        "data/2d/if/glow.NCLR_",
        "data/3d/scorenum",
        "data/2d/menu/stgsel_stginfo",
    ]


def repack_o1_stgsel_score_ncgr(
    o1_ncgr_dec: bytes,
    o1_nclr_dec: bytes,
    o2_st_ncgr_dec: bytes,
    o2_st_nclr_dec: bytes,
) -> bytes:
    """Port O1 KR 'Score' (32x16, tiles 38..45) onto O2 stgsel_stginfo.NCGR_ Cell 17 (tiles 70..81, pal2)."""
    o1_off, o1_sz = _extract_ncgr_data_offset(o1_ncgr_dec)
    o2_off, o2_sz = _extract_ncgr_data_offset(o2_st_ncgr_dec)
    assert o1_sz >= 46 * 32, f"O1 score_num.NCGR_ too small: {o1_sz}"
    assert o2_sz >= 82 * 32, f"O2 stgsel_stginfo.NCGR_ too small: {o2_sz}"

    p1 = o1_nclr_dec.find(b"TTLP")
    _, _, psz1, poff1 = struct.unpack_from("<IIII", o1_nclr_dec, p1 + 8)
    o1_cols = struct.unpack(f"<{psz1 // 2}H", o1_nclr_dec[p1 + 8 + poff1 : p1 + 8 + poff1 + psz1])

    p2 = o2_st_nclr_dec.find(b"TTLP")
    _, _, psz2, poff2 = struct.unpack_from("<IIII", o2_st_nclr_dec, p2 + 8)
    o2_cols = struct.unpack(f"<{psz2 // 2}H", o2_st_nclr_dec[p2 + 8 + poff2 : p2 + 8 + poff2 + psz2])
    pal2 = list(o2_cols[32:48])
    allowed = list(range(1, 16))

    remap: dict[int, int] = {0: 0}
    for ci in range(1, 16):
        r, g, b = bgr555_to_rgb(o1_cols[240 + ci])
        remap[ci] = _nearest_pal_index(r, g, b, pal2, allowed)

    src_tiles = o1_ncgr_dec[o1_off + 38 * 32 : o1_off + 46 * 32]
    remapped = _remap_4bpp_tiles(src_tiles, remap)
    out = bytearray(o2_st_ncgr_dec)
    # Cell 17: OAM 0 (32x16, tid=35 -> tiles 70..77) holds 'Score', OAM 1 (16x16, tid=39 -> tiles 78..81) cleared
    out[o2_off + 70 * 32 : o2_off + 78 * 32] = remapped
    out[o2_off + 78 * 32 : o2_off + 82 * 32] = b"\x00" * (4 * 32)
    return bytes(out)


def patch_localized_3d_hud(
    r1_files: dict[str, bytes],
    r2_files: dict[str, bytes],
) -> list[str]:
    """Port localized 3D/2D HUD textures when O1 differs from O1 JP.

    Uses content-based SHA-256 gating against the original O1 JP decompressed `.ntft_`
    so JP builds remain 100% byte-identical.
    """
    patched: list[str] = []

    for base, exp_tf_len in (("data/3d/osu_text", 2048), ("data/3d/achieve", 4096)):
        ntft_dec = decompress_auto(r1_files[f"{base}.ntft_"])
        if hashlib.sha256(ntft_dec).hexdigest() == O1J_3D_HUD_SHA256[base]:
            continue
        ntfp_dec = decompress_auto(r1_files[f"{base}.ntfp_"])
        assert len(ntft_dec) == exp_tf_len, f"{base}.ntft_: expected {exp_tf_len} B, got {len(ntft_dec)}"
        assert len(ntfp_dec) == 32, f"{base}.ntfp_: expected 32 B, got {len(ntfp_dec)}"
        r2_files[f"{base}.ntft_"] = lz77_compress(ntft_dec)
        r2_files[f"{base}.ntfp_"] = lz77_compress(ntfp_dec)
        patched.append(base)

    # 1. data/3d/hk/kiai_graph (128x16 -> 128x32 4bpp bottom zero-padded + O1 .ntfp_)
    kg_base = "data/3d/hk/kiai_graph"
    kg_tf = decompress_auto(r1_files[f"{kg_base}.ntft_"])
    if hashlib.sha256(kg_tf).hexdigest() != O1J_3D_HUD_SHA256[kg_base]:
        kg_pf = decompress_auto(r1_files[f"{kg_base}.ntfp_"])
        assert len(kg_pf) == 32, f"{kg_base}.ntfp_: expected 32 B, got {len(kg_pf)}"
        r2_files[f"{kg_base}.ntft_"] = lz77_compress(pad_o1_kiai_graph_ntft(kg_tf))
        r2_files[f"{kg_base}.ntfp_"] = lz77_compress(kg_pf)
        patched.append(kg_base)

    # 2. data/3d/text_mawase (64x32 -> 128x32 4bpp per-row right zero-padded + O1 .ntfp_)
    tm_base = "data/3d/text_mawase"
    tm_tf = decompress_auto(r1_files[f"{tm_base}.ntft_"])
    if hashlib.sha256(tm_tf).hexdigest() != O1J_3D_HUD_SHA256[tm_base]:
        tm_pf = decompress_auto(r1_files[f"{tm_base}.ntfp_"])
        assert len(tm_pf) == 32, f"{tm_base}.ntfp_: expected 32 B, got {len(tm_pf)}"
        r2_files[f"{tm_base}.ntft_"] = lz77_compress(pad_o1_text_mawase_ntft(tm_tf))
        r2_files[f"{tm_base}.ntfp_"] = lz77_compress(tm_pf)
        patched.append(tm_base)

    # 3 & 4. data/3d/touch_s (O2 .ntfp_ preserved) + data/2d/if/skipbtn.NCGR_ (O2 NCLR_/NCER_ preserved)
    ts_base = "data/3d/touch_s"
    ts_tf = decompress_auto(r1_files[f"{ts_base}.ntft_"])
    if hashlib.sha256(ts_tf).hexdigest() != O1J_3D_HUD_SHA256[ts_base]:
        o2_ts_tf = decompress_auto(r2_files[f"{ts_base}.ntft_"])
        r2_files[f"{ts_base}.ntft_"] = lz77_compress(repack_o1_touch_s_ntft(o2_ts_tf))
        o2_skip_ncgr = decompress_auto(r2_files["data/2d/if/skipbtn.NCGR_"])
        r2_files["data/2d/if/skipbtn.NCGR_"] = lz77_compress(repack_o1_skipbtn_ncgr(o2_ts_tf, o2_skip_ncgr))
        patched.extend([ts_base, "data/2d/if/skipbtn.NCGR_"])

    # 5. KR "Score" label in data/2d/menu/stgsel_stginfo.NCGR_ (Cell 17; score_num is JP/KR shared)
    sn_base = "data/2d/if/score_num"
    o1_sn_ncgr = decompress_auto(r1_files[f"{sn_base}.NCGR_"])
    if hashlib.sha256(o1_sn_ncgr).hexdigest() != O1J_3D_HUD_SHA256[sn_base]:
        o1_sn_nclr = decompress_auto(r1_files[f"{sn_base}.NCLR_"])
        o2_st_ncgr = decompress_auto(r2_files["data/2d/menu/stgsel_stginfo.NCGR_"])
        o2_st_nclr = decompress_auto(r2_files["data/2d/menu/stgsel_stginfo.NCLR_"])
        r2_files["data/2d/menu/stgsel_stginfo.NCGR_"] = lz77_compress(
            repack_o1_stgsel_score_ncgr(o1_sn_ncgr, o1_sn_nclr, o2_st_ncgr, o2_st_nclr)
        )
        patched.append("data/2d/menu/stgsel_stginfo.NCGR_")

    return patched


def repack_o1_stamp_ntft(o1_ntft_dec: bytes) -> bytes:
    """Repack O1 256x128 2bpp stamp texture (2 cells) into O2 512x128 2bpp layout (4 slots).

    O1 cell 0 (flower stamp) -> O2 slots 0 & 1; O1 cell 1 (circle stamp) -> O2 slot 2; slot 3 = 0.
    """
    if len(o1_ntft_dec) != 8192:
        raise ValueError(f"Expected 8192 B O1 stamp.ntft_, got {len(o1_ntft_dec)} B")
    out = bytearray(16384)
    for y in range(128):
        src_row = y * 64
        dst_row = y * 128
        flower = o1_ntft_dec[src_row : src_row + 32]
        circle = o1_ntft_dec[src_row + 32 : src_row + 64]
        out[dst_row : dst_row + 32] = flower
        out[dst_row + 32 : dst_row + 64] = flower
        out[dst_row + 64 : dst_row + 96] = circle
    return bytes(out)


def patch_o1_hk_stamp(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> None:
    """Port O1 result screen stamp (data/3d/hk/stamp.{ntft_,ntfp_}) onto O2 (JP/KR shared)."""
    tf_path = "data/3d/hk/stamp.ntft_"
    pf_path = "data/3d/hk/stamp.ntfp_"
    o1_tf = decompress_auto(r1_files[tf_path])
    o2_tf = decompress_auto(r2_files[tf_path])
    o1_pf = decompress_auto(r1_files[pf_path])
    o2_pf = decompress_auto(r2_files[pf_path])
    assert len(o1_tf) == 8192, f"{tf_path}: expected 8192 B O1, got {len(o1_tf)}"
    assert len(o2_tf) == 16384, f"{tf_path}: expected 16384 B O2, got {len(o2_tf)}"
    assert len(o1_pf) == 8, f"{pf_path}: expected 8 B O1, got {len(o1_pf)}"
    assert len(o2_pf) == 8, f"{pf_path}: expected 8 B O2, got {len(o2_pf)}"
    repacked = repack_o1_stamp_ntft(o1_tf)
    assert len(repacked) == 16384
    r2_files[tf_path] = lz77_compress(repacked)
    r2_files[pf_path] = lz77_compress(o1_pf)


# O2 OV0 (0x020B0338) / OV6 (0x020BACB8) 8-entry <Bbbbhh> top result layout tables
O2_HK_LAYOUT_TABLE_ORIG: tuple[tuple[int, int, int, int, int, int], ...] = (
    (3, 24, -28, -4, 131, 104),
    (3, 25, -28, -2, 131, 127),
    (3, 26, -28, -3, 131, 151),
    (3, 21, -23, 0, 131, 172),
    (3, 22, -29, -3, 209, 104),
    (3, 28, -29, -2, 209, 127),
    (3, 29, -29, -3, 209, 151),
    (7, 23, -34, 4, 37, 4),
)

# O1 6-item layout (300/100/50/X/MaxCombo + Score at y=80); slots 5..6 (geki/katu) hidden offscreen
O1_HK_LAYOUT_TABLE: tuple[tuple[int, int, int, int, int, int], ...] = (
    (3, 24, -34, -6, 40, 113),
    (3, 25, -33, -2, 40, 141),
    (3, 26, -31, -2, 40, 169),
    (3, 21, -30, -3, 208, 141),
    (3, 22, -58, 2, 208, 113),
    (3, 28, 0, 0, 300, 220),
    (3, 29, 0, 0, 300, 220),
    (7, 23, -34, -1, 104, 80),
)


def convert_o1_hk_bg_ue(
    o1_ncgr_raw: bytes,
    o1_nclr_raw: bytes,
    o1_nscr_raw: bytes,
    o2_nclr_raw: bytes,
) -> tuple[bytes, bytes, bytes]:
    """Convert O1 hk/bg_ue to O2 slot-15 Sub-BG format while preserving O2 slot 14 (hscr_stamp)."""
    cg = decompress_auto(o1_ncgr_raw)
    assert len(cg) == 10288, f"Expected 10288 B O1 bg_ue.NCGR_, got {len(cg)} B"

    sc = bytearray(decompress_auto(o1_nscr_raw))
    assert len(sc) == 4132, f"Expected 4132 B O1 bg_ue.NSCR_, got {len(sc)} B"
    spos = sc.find(b"NRCS")
    assert spos >= 0, "Missing NRCS in bg_ue.NSCR_"
    ssz = struct.unpack_from("<I", sc, spos + 16)[0]
    for i in range(ssz // 2):
        val = struct.unpack_from("<H", sc, spos + 20 + i * 2)[0]
        struct.pack_into("<H", sc, spos + 20 + i * 2, (val & 0x0FFF) | (15 << 12))

    cl1 = decompress_auto(o1_nclr_raw)
    cl2 = bytearray(decompress_auto(o2_nclr_raw))
    assert len(cl2) == 552, f"Expected 552 B O2 bg_ue.NCLR_, got {len(cl2)} B"
    tpos1 = cl1.find(b"TTLP")
    tpos2 = cl2.find(b"TTLP")
    assert tpos1 >= 0 and tpos2 >= 0, "Missing TTLP in bg_ue.NCLR_"
    poff1 = struct.unpack_from("<I", cl1, tpos1 + 20)[0]
    poff2 = struct.unpack_from("<I", cl2, tpos2 + 20)[0]
    pal1_base = tpos1 + 8 + poff1
    pal2_base = tpos2 + 8 + poff2
    cl2[pal2_base + 15 * 32 : pal2_base + 16 * 32] = cl1[pal1_base : pal1_base + 32]
    struct.pack_into("<H", cl2, pal2_base + 15 * 32, 0x03E0)

    return lz77_compress(cg), lz77_compress(bytes(cl2)), lz77_compress(bytes(sc))


def build_o1_hk_result_nclr(o1_s01_nclr_raw: bytes, o2_result_nclr_raw: bytes) -> bytes:
    """Build O2 hk/result.NCLR_ from O1 s01.NCLR_ slots 0..13 while protecting slots 14..15."""
    cl1 = decompress_auto(o1_s01_nclr_raw)
    cl2 = bytearray(decompress_auto(o2_result_nclr_raw))
    assert len(cl2) == 552, f"Expected 552 B O2 result.NCLR_, got {len(cl2)} B"
    tpos1 = cl1.find(b"TTLP")
    tpos2 = cl2.find(b"TTLP")
    assert tpos1 >= 0 and tpos2 >= 0, "Missing TTLP in result/s01 NCLR_"
    poff1 = struct.unpack_from("<I", cl1, tpos1 + 20)[0]
    poff2 = struct.unpack_from("<I", cl2, tpos2 + 20)[0]
    pal1_base = tpos1 + 8 + poff1
    pal2_base = tpos2 + 8 + poff2
    cl2[pal2_base : pal2_base + 14 * 32] = cl1[pal1_base : pal1_base + 14 * 32]
    for p in range(14):
        struct.pack_into("<H", cl2, pal2_base + p * 32, 0x03E0)
    return lz77_compress(bytes(cl2))


def _parse_ncer_cells(ncer_dec: bytes) -> list[tuple[int, list[tuple[int, int, int]]]]:
    """Parse KBEC cells into [(cell_attr, [(a0, a1, a2), ...]), ...]."""
    kpos = ncer_dec.find(b"KBEC")
    assert kpos >= 0, "Missing KBEC in NCER"
    ncells, attr, doff = struct.unpack_from("<HHI", ncer_dec, kpos + 8)
    entry_sz = 16 if (attr & 1) else 8
    base = kpos + 8 + doff
    oam_base = base + ncells * entry_sz
    cells: list[tuple[int, list[tuple[int, int, int]]]] = []
    for ci in range(ncells):
        nobj, cattr, ptr = struct.unpack_from("<HHI", ncer_dec, base + ci * entry_sz)
        oams = [
            struct.unpack_from("<HHH", ncer_dec, oam_base + ptr + oi * 6)
            for oi in range(nobj)
        ]
        cells.append((cattr, oams))
    return cells


def _build_ncer_from_o2_template(
    o2_tpl_dec: bytes,
    cells: list[tuple[int, list[tuple[int, int, int]]]],
) -> bytes:
    """Rebuild an O2-compatible NCER (attr=0, doff=0x18, mapping=1) preserving trailing blocks."""
    kpos = o2_tpl_dec.find(b"KBEC")
    assert kpos >= 0, "Missing KBEC in O2 NCER template"
    orig_kbec_sz = struct.unpack_from("<I", o2_tpl_dec, kpos + 4)[0]
    trailing = o2_tpl_dec[kpos + orig_kbec_sz :]

    ncells = len(cells)
    hdr_tail = bytearray(o2_tpl_dec[kpos + 8 : kpos + 32])
    struct.pack_into("<HHII", hdr_tail, 0, ncells, 0, 0x18, 1)

    cell_table = bytearray()
    oam_blob = bytearray()
    for cattr, oams in cells:
        nobj = len(oams)
        ptr = len(oam_blob) if nobj else 0
        cell_table.extend(struct.pack("<HHI", nobj, cattr if nobj else 0, ptr))
        for a0, a1, a2 in oams:
            oam_blob.extend(struct.pack("<HHH", a0, a1, a2))

    kbec_body = bytearray(hdr_tail) + cell_table + oam_blob
    pad = (-len(kbec_body)) & 3
    kbec_body.extend(b"\x00" * pad)
    new_kbec_sz = 8 + len(kbec_body)

    out = bytearray(o2_tpl_dec[:kpos])
    out.extend(b"KBEC")
    out.extend(struct.pack("<I", new_kbec_sz))
    out.extend(kbec_body)
    out.extend(trailing)
    struct.pack_into("<I", out, 8, len(out))
    return bytes(out)


def convert_o1_hk_num_ncer(o1_num_ncer_raw: bytes, o2_num_ncer_raw: bytes) -> bytes:
    """Convert O1 18-cell hk/num.NCER_ into O2 32-cell mapping=1 layout."""
    o1_cells = _parse_ncer_cells(decompress_auto(o1_num_ncer_raw))
    assert len(o1_cells) == 18, f"Expected 18 O1 num cells, got {len(o1_cells)}"
    o2_tpl = decompress_auto(o2_num_ncer_raw)

    remapped: list[tuple[int, list[tuple[int, int, int]]]] = [o1_cells[0]]  # 0: empty
    remapped.extend(o1_cells[1:11])  # 1..10: Score digits 0..9
    remapped.extend(o1_cells[1:11])  # 11..20: stat digits 0..9 (shared)
    for idx in (11, 12, 13, 14, 15, 16, 17):  # 21..27: X, MaxCombo, Score, 300, 100, 50, PERFECT!!
        remapped.append(o1_cells[idx])
    remapped.extend([(0, []) for _ in range(4)])  # 28..31: unused geki/katu/icons
    assert len(remapped) == 32
    return lz77_compress(_build_ncer_from_o2_template(o2_tpl, remapped))


def convert_o1_hk_rank_ncer(o1_rank_ncer_raw: bytes, o2_rank_ncer_raw: bytes) -> bytes:
    """Convert O1 7-cell hk/rank.NCER_ into O2 7-cell mapping=1 layout (cell 5 = centered HI SCORE!)."""
    o1_cells = _parse_ncer_cells(decompress_auto(o1_rank_ncer_raw))
    assert len(o1_cells) == 7, f"Expected 7 O1 rank cells, got {len(o1_cells)}"
    o2_tpl = decompress_auto(o2_rank_ncer_raw)

    hiscore_cattr, hiscore_oams_src = o1_cells[6]
    hiscore_oams = [
        (
            (a0 & 0xFF00) | (((a0 & 0xFF) - 8) & 0xFF),
            (a1 & 0xFE00) | (((a1 & 0x1FF) - 44) & 0x1FF),
            a2,
        )
        for a0, a1, a2 in hiscore_oams_src
    ]
    remapped = list(o1_cells[0:5]) + [(hiscore_cattr, hiscore_oams), (0, [])]
    assert len(remapped) == 7
    return lz77_compress(_build_ncer_from_o2_template(o2_tpl, remapped))


def patch_o1_hk_top_and_bg(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> None:
    """Port O1 result screen backgrounds, result.NCLR_, num, and rank onto O2 (JP/KR shared)."""
    for ext in ("NCGR_", "NCLR_", "NSCR_"):
        dec = decompress_auto(r1_files[f"data/2d/hk/bg_btm.{ext}"])
        comp = lz77_compress(dec)
        r2_files[f"data/2d/hk/bg_btm.{ext}"] = comp
        r2_files[f"data/2d/hk/bg15A_btm.{ext}"] = comp

    ue_cg, ue_cl, ue_sc = convert_o1_hk_bg_ue(
        r1_files["data/2d/hk/bg_ue.NCGR_"],
        r1_files["data/2d/hk/bg_ue.NCLR_"],
        r1_files["data/2d/hk/bg_ue.NSCR_"],
        r2_files["data/2d/hk/bg_ue.NCLR_"],
    )
    r2_files["data/2d/hk/bg_ue.NCGR_"] = ue_cg
    r2_files["data/2d/hk/bg_ue.NCLR_"] = ue_cl
    r2_files["data/2d/hk/bg_ue.NSCR_"] = ue_sc
    r2_files["data/2d/hk/bg15A_ue.NCGR_"] = ue_cg
    r2_files["data/2d/hk/bg15A_ue.NSCR_"] = ue_sc

    r2_files["data/2d/hk/result.NCLR_"] = build_o1_hk_result_nclr(
        r1_files["data/2d/hk/s01.NCLR_"],
        r2_files["data/2d/hk/result.NCLR_"],
    )

    for base in ("data/2d/hk/num", "data/2d/hk/rank"):
        cg1 = decompress_auto(r1_files[f"{base}.NCGR_"])
        cg2 = decompress_auto(r2_files[f"{base}.NCGR_"])
        assert len(cg1) <= len(cg2), f"{base}.NCGR_: O1 {len(cg1)} B > O2 {len(cg2)} B"
        r2_files[f"{base}.NCGR_"] = lz77_compress(cg1)

    r2_files["data/2d/hk/num.NCER_"] = convert_o1_hk_num_ncer(
        r1_files["data/2d/hk/num.NCER_"],
        r2_files["data/2d/hk/num.NCER_"],
    )
    r2_files["data/2d/hk/rank.NCER_"] = convert_o1_hk_rank_ncer(
        r1_files["data/2d/hk/rank.NCER_"],
        r2_files["data/2d/hk/rank.NCER_"],
    )


def remove_stgsel_single_mode_banner(ncer_raw: bytes) -> bytes:
    """Hide the top-left 'ひとりで応援' banner (Cell 21) in stgsel_clrnum.NCER_."""
    dec = bytearray(decompress_auto(ncer_raw))
    magic, bom, ver, fsize, hlen, nsec = struct.unpack_from("<4sHHIHH", dec, 0)
    assert magic == b"RECN" and hlen == 16 and nsec >= 1, (
        f"Unexpected NCER header: {magic!r}, hlen={hlen}, nsec={nsec}"
    )
    smagic, ssize, num_cells, cell_type, bank_off = struct.unpack_from("<4sIHHI", dec, 16)
    assert smagic == b"KBEC", f"Unexpected CEBK magic: {smagic!r}"
    assert num_cells > 21, f"Expected > 21 cells in stgsel_clrnum.NCER_, got {num_cells}"
    cell_stride = 16 if cell_type == 1 else 8
    cell21_off = 16 + 8 + bank_off + 21 * cell_stride
    assert cell21_off == 0x180, f"Expected Cell 21 header at 0x180, got {hex(cell21_off)}"
    num_oam = struct.unpack_from("<H", dec, cell21_off)[0]
    assert num_oam == 6, f"Expected Cell 21 num_oam == 6, got {num_oam}"
    struct.pack_into("<H", dec, cell21_off, 0)
    return lz77_compress(bytes(dec))


def decode_8bpp_bg_256x256(ncgr_dec: bytes, nscr_dec: bytes) -> bytearray:
    """Decode the left 256x256 region of an 8bpp Nitro NCGR+NSCR pair into a 256x256 uint8 buffer."""
    magic, _, _, _, hlen, _ = struct.unpack_from("<4sHHIHH", ncgr_dec, 0)
    assert magic == b"RGCN" and hlen == 16, f"Unexpected NCGR header: {magic!r}, hlen={hlen}"
    smagic, _, _, _, fmt, _, _, tile_dsize, doff = struct.unpack_from("<4sIHHIIIII", ncgr_dec, 16)
    assert smagic == b"RAHC" and fmt == 4, f"Expected 8bpp RAHC (fmt=4), got {smagic!r}, fmt={fmt}"
    tile_off = 16 + 8 + doff
    tile_data = ncgr_dec[tile_off : tile_off + tile_dsize]
    num_tiles = tile_dsize // 64

    nmagic, _, _, _, nhlen, _ = struct.unpack_from("<4sHHIHH", nscr_dec, 0)
    assert nmagic == b"RCSN" and nhlen == 16, f"Unexpected NSCR header: {nmagic!r}, hlen={nhlen}"
    nsmagic, _, w, h, col, _, dsize = struct.unpack_from("<4sIHHHHI", nscr_dec, 16)
    assert nsmagic == b"NRCS" and col == 1, f"Expected 8bpp NRCS (col=1), got {nsmagic!r}, col={col}"
    assert w >= 256 and h == 256 and dsize >= 2048, f"Unexpected NSCR dims/size: {w}x{h}, dsize={dsize}"

    entries = struct.unpack_from("<1024H", nscr_dec, 36)
    buf = bytearray(256 * 256)
    for ty in range(32):
        for tx in range(32):
            entry = entries[ty * 32 + tx]
            tid = entry & 0x3FF
            assert tid < num_tiles, f"Tile ID {tid} out of range (num_tiles={num_tiles})"
            hflip = bool(entry & 0x400)
            vflip = bool(entry & 0x800)
            tbase = tid * 64
            for py in range(8):
                sy = 7 - py if vflip else py
                src_row = tbase + sy * 8
                dst_row = (ty * 8 + py) * 256 + tx * 8
                if hflip:
                    for px in range(8):
                        buf[dst_row + px] = tile_data[src_row + (7 - px)]
                else:
                    buf[dst_row : dst_row + 8] = tile_data[src_row : src_row + 8]
    return buf


def repack_shifted_8bpp_bg_256x256(
    ncgr_raw: bytes,
    nscr_raw: bytes,
    dx: int = 20,
    dy: int = 0,
) -> tuple[bytes, bytes, int, int]:
    """Decode left 256x256 of an 8bpp NCGR+NSCR, shift by (dx, dy), and repack into 256x256 NCGR+NSCR."""
    ncgr_dec = decompress_auto(ncgr_raw)
    nscr_dec = decompress_auto(nscr_raw)

    magic, bom, ver, _, hlen, nsec = struct.unpack_from("<4sHHIHH", ncgr_dec, 0)
    assert magic == b"RGCN" and hlen == 16 and nsec == 1, (
        f"Unexpected NCGR header: {magic!r}, hlen={hlen}, nsec={nsec}"
    )
    smagic, _, _, _, fmt, map_flag, tiled_flag, _, doff = struct.unpack_from("<4sIHHIIIII", ncgr_dec, 16)
    assert smagic == b"RAHC" and fmt == 4 and doff == 24, (
        f"Unexpected RAHC header: {smagic!r}, fmt={fmt}, doff={doff}"
    )

    nmagic, nbom, nver, _, nhlen, nnsec = struct.unpack_from("<4sHHIHH", nscr_dec, 0)
    assert nmagic == b"RCSN" and nhlen == 16 and nnsec == 1, (
        f"Unexpected NSCR header: {nmagic!r}, hlen={nhlen}, nsec={nnsec}"
    )
    nsmagic, _, nw, nh, col, bgtype, ndsize = struct.unpack_from("<4sIHHHHI", nscr_dec, 16)
    assert nsmagic == b"NRCS" and (nw, nh) == (512, 256) and col == 1 and ndsize >= 2048, (
        f"Unexpected NRCS header: {nsmagic!r}, {nw}x{nh}, col={col}, dsize={ndsize}"
    )

    src_buf = decode_8bpp_bg_256x256(ncgr_dec, nscr_dec)
    shifted = bytearray(256 * 256)
    for y in range(256):
        sy = y - dy
        if 0 <= sy < 256:
            if dx >= 0:
                if dx < 256:
                    shifted[y * 256 + dx : y * 256 + 256] = src_buf[sy * 256 : sy * 256 + (256 - dx)]
            else:
                if -dx < 256:
                    shifted[y * 256 : y * 256 + (256 + dx)] = src_buf[sy * 256 - dx : sy * 256 + 256]

    zero_tile = bytes(64)
    tile_map: dict[bytes, int] = {zero_tile: 0}
    tiles: list[bytes] = [zero_tile]
    scr_entries = [0] * 1024
    for ty in range(32):
        for tx in range(32):
            tile = bytearray(64)
            for py in range(8):
                r = (ty * 8 + py) * 256 + tx * 8
                tile[py * 8 : py * 8 + 8] = shifted[r : r + 8]
            tb = bytes(tile)
            tid = tile_map.get(tb)
            if tid is None:
                tid = len(tiles)
                tile_map[tb] = tid
                tiles.append(tb)
            scr_entries[ty * 32 + tx] = tid

    num_tiles = len(tiles)
    tile_blob = b"".join(tiles)
    new_dsize = len(tile_blob)
    assert num_tiles <= 1024, f"Repacked tile count {num_tiles} exceeds 10-bit NSCR limit"
    assert new_dsize <= 32768, f"Repacked tile data {new_dsize} B exceeds 32 KB VRAM budget"

    new_rahc_ssize = 32 + new_dsize
    new_ncgr_fsize = 16 + new_rahc_ssize
    ncgr_out = (
        struct.pack("<4sHHIHH", b"RGCN", bom, ver, new_ncgr_fsize, 16, 1)
        + struct.pack("<4sIHHIIIII", b"RAHC", new_rahc_ssize, num_tiles, 1, fmt, map_flag, tiled_flag, new_dsize, 24)
        + tile_blob
    )
    assert len(ncgr_out) == new_ncgr_fsize

    new_nscr_dsize = 2048
    new_nscr_ssize = 20 + new_nscr_dsize  # 2068
    new_nscr_fsize = 16 + new_nscr_ssize  # 2084
    nscr_out = (
        struct.pack("<4sHHIHH", b"RCSN", nbom, nver, new_nscr_fsize, 16, 1)
        + struct.pack("<4sIHHHHI", b"NRCS", new_nscr_ssize, 256, 256, col, bgtype, new_nscr_dsize)
        + struct.pack("<1024H", *scr_entries)
    )
    assert len(nscr_out) == 2084
    return lz77_compress(ncgr_out), lz77_compress(nscr_out), num_tiles, new_dsize


def patch_o1_stgsel_top_bg(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> None:
    """Port O1 stage select top-screen BG (Sub BG3), +20px character layer (Sub BG2), and remove single-mode banner."""
    # 1. Background layer (Sub BG3, 4bpp < 32 KB): O1 data/2d/bg/stgsel_bg.{NCGR_,NSCR_,NCLR_}
    bg_comp: dict[str, bytes] = {}
    for ext in ("NCGR_", "NSCR_", "NCLR_"):
        dec = decompress_auto(r1_files[f"data/2d/bg/stgsel_bg.{ext}"])
        if ext == "NCGR_":
            tile_dsize = struct.unpack_from("<I", dec, 40)[0]
            assert tile_dsize < 32768, f"stgsel_bg.NCGR_ tile data {tile_dsize} >= 32 KB"
        bg_comp[ext] = lz77_compress(dec)

    for diff_idx in range(4):
        for ext in ("NCGR_", "NSCR_", "NCLR_"):
            r2_files[f"data/2d/menu/stgsel_chr0{diff_idx}_1.{ext}"] = bg_comp[ext]
        for sub_idx in (0, 1):
            for ext in ("NCGR_", "NSCR_", "NCLR_"):
                dst = f"data/2d/menu/stgsel_bg_t2_{diff_idx}{sub_idx}.{ext}"
                if dst in r2_files:
                    r2_files[dst] = bg_comp[ext]

    # 2. Per-difficulty character layer (Sub BG2, 8bpp <= 32 KB): O1 data/2d/bg/m_s_{0..3}.{NCGR_,NSCR_} (+20px right shift)
    for diff_idx in range(4):
        ncgr_comp, nscr_comp, num_tiles, tile_dsize = repack_shifted_8bpp_bg_256x256(
            r1_files[f"data/2d/bg/m_s_{diff_idx}.NCGR_"],
            r1_files[f"data/2d/bg/m_s_{diff_idx}.NSCR_"],
            dx=20,
            dy=0,
        )
        assert tile_dsize <= 32768, f"stgsel_chr0{diff_idx}_2 tile data {tile_dsize} > 32 KB"
        r2_files[f"data/2d/menu/stgsel_chr0{diff_idx}_2.NCGR_"] = ncgr_comp
        r2_files[f"data/2d/menu/stgsel_chr0{diff_idx}_2.NSCR_"] = nscr_comp

    # 3. Remove top-left 'ひとりで応援' banner (Cell 21) from stgsel_clrnum.NCER_
    r2_files["data/2d/menu/stgsel_clrnum.NCER_"] = remove_stgsel_single_mode_banner(
        r2_files["data/2d/menu/stgsel_clrnum.NCER_"]
    )


# Track B: main menu top/bottom BG (O1 data/2d/bg/m_s_bg_0{1,2} 8bpp -> O2 data/2d/menu/top_bg_* 4bpp)
O1_MAIN_MENU_BG_MAP = {
    # O1 source: (O2 NCGR/NSCR destinations, O2 NCLR destination, crop NSCR to top 256x256)
    "m_s_bg_01": (("top_bg_t1", "top_bg_t1clr"), "top_bg_t", False),
    "m_s_bg_02": (("top_bg_b",), "top_bg_b", True),
}


def convert_8bpp_bg_to_4bpp(
    ncgr_raw: bytes,
    nscr_raw: bytes,
    nclr_raw: bytes,
    tpl_ncgr_raw: bytes,
    tpl_nscr_raw: bytes,
    tpl_nclr_raw: bytes,
    crop_256x256: bool = False,
) -> tuple[bytes, bytes, bytes, dict]:
    """Losslessly convert an 8bpp NCGR/NSCR/NCLR BG into 4bpp (NCGR fmt=3, NSCR col=0, NCLR fmt=3).

    Pixel 0 stays local 0 (transparent); opaque pixel p is packed as p % 16 and its tile's NSCR entry
    receives (p // 16) << 12. Every tile must use a single 16-color bank. Opaque pixels with p % 16 == 0
    are remapped to an unused local slot 1..15 of the same bank (palette color copied); none may remain.
    Headers (BOM/version/map/tiled flags, BG type, optional CPOS section) follow the O2 templates.
    """
    g = decompress_auto(ncgr_raw)
    s = decompress_auto(nscr_raw)
    c = decompress_auto(nclr_raw)
    tg = decompress_auto(tpl_ncgr_raw)
    ts = decompress_auto(tpl_nscr_raw)
    tc = decompress_auto(tpl_nclr_raw)

    # --- Source NCGR (8bpp) ---
    magic, _, _, _, hlen, _ = struct.unpack_from("<4sHHIHH", g, 0)
    assert magic == b"RGCN" and hlen == 16, f"Unexpected NCGR header: {magic!r}, hlen={hlen}"
    smagic, _, _, _, fmt, _, _, tile_dsize, doff = struct.unpack_from("<4sIHHIIIII", g, 16)
    assert smagic == b"RAHC" and fmt == 4 and doff == 24, f"Expected 8bpp RAHC: {smagic!r}, fmt={fmt}, doff={doff}"
    assert tile_dsize % 64 == 0
    src_tiles = g[48 : 48 + tile_dsize]
    num_tiles = tile_dsize // 64

    # --- Source NSCR (8bpp, col=1) ---
    nmagic, _, _, _, nhlen, _ = struct.unpack_from("<4sHHIHH", s, 0)
    assert nmagic == b"RCSN" and nhlen == 16, f"Unexpected NSCR header: {nmagic!r}, hlen={nhlen}"
    nsmagic, _, sw, sh, scol, _, sdsize = struct.unpack_from("<4sIHHHHI", s, 16)
    assert nsmagic == b"NRCS" and scol == 1 and sw == 256 and sdsize == sw * sh // 32, (
        f"Unexpected source NRCS: {nsmagic!r}, {sw}x{sh}, col={scol}, dsize={sdsize}"
    )
    if crop_256x256:
        assert sh >= 256, f"Cannot crop {sw}x{sh} NSCR to 256x256"
    else:
        assert sh == 256, f"Expected 256x256 NSCR, got {sw}x{sh}"
    entries = list(struct.unpack_from("<1024H", s, 36))  # top 256x256 (row-major 32x32)
    assert all((e >> 12) == 0 for e in entries), "8bpp NSCR entries unexpectedly carry palette bits"
    assert all((e & 0x3FF) < num_tiles for e in entries), "NSCR tile index out of range"

    # --- Source NCLR (256 colors) ---
    cmagic = c[:4]
    assert cmagic == b"RLCN", f"Unexpected NCLR magic {cmagic!r}"
    pmagic, _, _, _, pdsize, poff = struct.unpack_from("<4sIIIII", c, 16)
    assert pmagic == b"TTLP" and pdsize >= 512, f"Unexpected TTLP: {pmagic!r}, dsize={pdsize}"
    pal = list(struct.unpack_from("<256H", c, 24 + poff))

    # --- Per-tile bank detection (single bank assertion) ---
    tile_bank = [0] * num_tiles
    bank_used_slots: dict[int, set[int]] = {}
    for t in range(num_tiles):
        opaque = [p for p in src_tiles[t * 64 : t * 64 + 64] if p > 0]
        banks = {p // 16 for p in opaque}
        assert len(banks) <= 1, f"Tile {t} spans multiple 16-color banks {sorted(banks)}"
        b = banks.pop() if banks else 0
        tile_bank[t] = b
        bank_used_slots.setdefault(b, set()).update(p % 16 for p in opaque)

    # --- Remap opaque p % 16 == 0 pixels to an unused local slot 1..15 of the same bank ---
    remap: dict[int, int] = {}
    for b, used in sorted(bank_used_slots.items()):
        if 0 in used and b * 16 > 0:
            free = [k for k in range(1, 16) if k not in used]
            assert free, f"Bank {b}: no unused slot 1..15 to remap opaque index {b * 16}"
            slot = free[0]
            pal[b * 16 + slot] = pal[b * 16]
            used.add(slot)
            remap[b * 16] = b * 16 + slot

    # --- Pack 4bpp tiles ---
    out_tiles = bytearray(num_tiles * 32)
    for t in range(num_tiles):
        src = src_tiles[t * 64 : t * 64 + 64]
        for i in range(0, 64, 2):
            p0 = remap.get(src[i], src[i])
            p1 = remap.get(src[i + 1], src[i + 1])
            l0 = p0 % 16
            l1 = p1 % 16
            assert (p0 == 0) == (l0 == 0) and (p1 == 0) == (l1 == 0), f"Tile {t}: opaque pixel packs to local 0"
            out_tiles[t * 32 + i // 2] = l0 | (l1 << 4)

    # Lossless round-trip check: 4bpp local + bank*16 reproduces the (remapped) 8bpp index for every pixel.
    for t in range(num_tiles):
        b = tile_bank[t]
        for i in range(64):
            byte = out_tiles[t * 32 + i // 2]
            loc = (byte >> (4 * (i & 1))) & 0xF
            src_p = src_tiles[t * 64 + i]
            exp = remap.get(src_p, src_p)
            got = (b * 16 + loc) if loc else 0
            assert got == exp and pal[got] == pal[src_p], f"Tile {t} px {i}: 4bpp round-trip mismatch"

    new_entries = [(e & 0x0FFF) | (tile_bank[e & 0x3FF] << 12) for e in entries]

    # --- Build NCGR (4bpp) from O2 template ---
    t_magic, t_bom, t_ver, _, t_hlen, t_nsec = struct.unpack_from("<4sHHIHH", tg, 0)
    assert t_magic == b"RGCN" and t_hlen == 16 and t_nsec in (1, 2)
    t_smagic, t_ssize, _, _, t_fmt, t_map, t_tiled, _, t_doff = struct.unpack_from("<4sIHHIIIII", tg, 16)
    assert t_smagic == b"RAHC" and t_fmt == 3 and t_doff == 24, f"Unexpected O2 RAHC template: fmt={t_fmt}"
    cpos = b""
    if t_nsec == 2:
        cpos_off = 16 + t_ssize
        assert tg[cpos_off : cpos_off + 4] == b"SOPC" and struct.unpack_from("<I", tg, cpos_off + 4)[0] == 16
    if num_tiles % 32 == 0:
        h_tiles, w_tiles = num_tiles // 32, 32
    else:
        h_tiles, w_tiles = 1, num_tiles
    if t_nsec == 2:
        cpos = tg[cpos_off : cpos_off + 12] + struct.pack("<HH", w_tiles, h_tiles)
    new_dsize = len(out_tiles)
    rahc_ssize = 32 + new_dsize
    ncgr_fsize = 16 + rahc_ssize + len(cpos)
    ncgr_out = (
        struct.pack("<4sHHIHH", b"RGCN", t_bom, t_ver, ncgr_fsize, 16, t_nsec)
        + struct.pack("<4sIHHIIIII", b"RAHC", rahc_ssize, h_tiles, w_tiles, 3, t_map, t_tiled, new_dsize, 24)
        + bytes(out_tiles)
        + cpos
    )
    assert len(ncgr_out) == ncgr_fsize

    # --- Build NSCR (256x256, col=0) from O2 template ---
    ts_magic, ts_bom, ts_ver, _, ts_hlen, ts_nsec = struct.unpack_from("<4sHHIHH", ts, 0)
    assert ts_magic == b"RCSN" and ts_hlen == 16 and ts_nsec == 1
    _, _, tw, th, tcol, tbgtype, tdsize = struct.unpack_from("<4sIHHHHI", ts, 16)
    assert (tw, th, tcol, tdsize) == (256, 256, 0, 2048), f"Unexpected O2 NRCS template: {(tw, th, tcol, tdsize)}"
    nscr_out = (
        struct.pack("<4sHHIHH", b"RCSN", ts_bom, ts_ver, 16 + 20 + 2048, 16, 1)
        + struct.pack("<4sIHHHHI", b"NRCS", 20 + 2048, 256, 256, 0, tbgtype, 2048)
        + struct.pack("<1024H", *new_entries)
    )

    # --- Build NCLR (fmt=3, 16 banks x 16 colors) from O2 template ---
    tc_magic = tc[:4]
    assert tc_magic == b"RLCN"
    tp_magic, _, tp_fmt, _, tp_dsize, tp_off = struct.unpack_from("<4sIIIII", tc, 16)
    assert tp_magic == b"TTLP" and tp_fmt == 3 and tp_dsize == 512 and len(tc) == 24 + tp_off + 512, (
        f"Unexpected O2 TTLP template: fmt={tp_fmt}, dsize={tp_dsize}, len={len(tc)}"
    )
    nclr_out = bytearray(tc)
    nclr_out[24 + tp_off : 24 + tp_off + 512] = struct.pack("<256H", *pal)

    stats = {
        "num_tiles": num_tiles,
        "tile_dsize": new_dsize,
        "banks": sorted({tile_bank[e & 0x3FF] for e in entries}),
        "remapped": dict(remap),
    }
    return lz77_compress(ncgr_out), lz77_compress(nscr_out), lz77_compress(bytes(nclr_out)), stats


def patch_o1_main_menu_bg(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> dict[str, dict]:
    """Track B: map O1 main menu top/bottom 8bpp BGs onto O2 top_bg_* as lossless 4bpp (JP/KR shared, 0 B code)."""
    report: dict[str, dict] = {}
    for o1_name, (dst_bgs, dst_pal, crop) in O1_MAIN_MENU_BG_MAP.items():
        tpl = dst_bgs[0]
        ncgr_c, nscr_c, nclr_c, stats = convert_8bpp_bg_to_4bpp(
            r1_files[f"data/2d/bg/{o1_name}.NCGR_"],
            r1_files[f"data/2d/bg/{o1_name}.NSCR_"],
            r1_files[f"data/2d/bg/{o1_name}.NCLR_"],
            r2_files[f"data/2d/menu/{tpl}.NCGR_"],
            r2_files[f"data/2d/menu/{tpl}.NSCR_"],
            r2_files[f"data/2d/menu/{dst_pal}.NCLR_"],
            crop_256x256=crop,
        )
        assert stats["tile_dsize"] < 32768, f"{o1_name} 4bpp tile data {stats['tile_dsize']} B >= 32 KB"
        for dst in dst_bgs:
            r2_files[f"data/2d/menu/{dst}.NCGR_"] = ncgr_c
            r2_files[f"data/2d/menu/{dst}.NSCR_"] = nscr_c
        r2_files[f"data/2d/menu/{dst_pal}.NCLR_"] = nclr_c
        report[o1_name] = stats
    return report


def convert_4bpp_bg_to_o2_template(
    ncgr_raw: bytes,
    nscr_raw: bytes,
    nclr_raw: bytes,
    tpl_ncgr_raw: bytes,
    tpl_nscr_raw: bytes,
    tpl_nclr_raw: bytes,
) -> tuple[bytes, bytes, bytes]:
    """Repack an O1 4bpp 256x256 BG (NCGR fmt=3, NSCR col=0, NCLR fmt=3) using O2 header templates."""
    g = decompress_auto(ncgr_raw)
    s = decompress_auto(nscr_raw)
    c = decompress_auto(nclr_raw)
    tg = decompress_auto(tpl_ncgr_raw)
    ts = decompress_auto(tpl_nscr_raw)
    tc = decompress_auto(tpl_nclr_raw)

    # Source NCGR (4bpp)
    assert g[:4] == b"RGCN" and struct.unpack_from("<H", g, 12)[0] == 16
    smagic, _, h_tiles, w_tiles, fmt, _, _, tile_dsize, doff = struct.unpack_from("<4sIHHIIIII", g, 16)
    assert smagic == b"RAHC" and fmt == 3 and doff == 24 and tile_dsize % 32 == 0 and tile_dsize < 32768, (
        f"Unexpected O1 4bpp RAHC: {smagic!r}, fmt={fmt}, dsize={tile_dsize}"
    )
    tile_data = g[48 : 48 + tile_dsize]
    num_tiles = tile_dsize // 32

    # Source NSCR (256x256, col=0)
    assert s[:4] == b"RCSN" and struct.unpack_from("<H", s, 12)[0] == 16
    nsmagic, _, sw, sh, scol, _, sdsize = struct.unpack_from("<4sIHHHHI", s, 16)
    assert nsmagic == b"NRCS" and (sw, sh, scol, sdsize) == (256, 256, 0, 2048), (
        f"Unexpected O1 4bpp NRCS: {nsmagic!r}, {(sw, sh, scol, sdsize)}"
    )
    scr_data = s[36 : 36 + 2048]
    for e in struct.unpack_from("<1024H", scr_data, 0):
        assert (e & 0x3FF) < num_tiles, f"NSCR tile index {e & 0x3FF} >= {num_tiles}"

    # Source NCLR (fmt=3, 512 B)
    assert c[:4] == b"RLCN"
    pmagic, _, pfmt, _, pdsize, poff = struct.unpack_from("<4sIIIII", c, 16)
    assert pmagic == b"TTLP" and pfmt == 3 and pdsize == 512, f"Unexpected O1 TTLP: fmt={pfmt}, dsize={pdsize}"
    pal_data = c[24 + poff : 24 + poff + 512]

    # Build NCGR from O2 template
    t_magic, t_bom, t_ver, _, t_hlen, t_nsec = struct.unpack_from("<4sHHIHH", tg, 0)
    assert t_magic == b"RGCN" and t_hlen == 16 and t_nsec in (1, 2)
    t_smagic, t_ssize, _, _, t_fmt, t_map, t_tiled, _, t_doff = struct.unpack_from("<4sIHHIIIII", tg, 16)
    assert t_smagic == b"RAHC" and t_fmt == 3 and t_doff == 24
    cpos = b""
    if t_nsec == 2:
        cpos_off = 16 + t_ssize
        assert tg[cpos_off : cpos_off + 4] == b"SOPC" and struct.unpack_from("<I", tg, cpos_off + 4)[0] == 16
        cpos = tg[cpos_off : cpos_off + 12] + struct.pack("<HH", w_tiles, h_tiles)
    rahc_ssize = 32 + tile_dsize
    ncgr_fsize = 16 + rahc_ssize + len(cpos)
    ncgr_out = (
        struct.pack("<4sHHIHH", b"RGCN", t_bom, t_ver, ncgr_fsize, 16, t_nsec)
        + struct.pack("<4sIHHIIIII", b"RAHC", rahc_ssize, h_tiles, w_tiles, 3, t_map, t_tiled, tile_dsize, 24)
        + tile_data
        + cpos
    )
    assert len(ncgr_out) == ncgr_fsize

    # Build NSCR from O2 template
    ts_magic, ts_bom, ts_ver, _, ts_hlen, ts_nsec = struct.unpack_from("<4sHHIHH", ts, 0)
    assert ts_magic == b"RCSN" and ts_hlen == 16 and ts_nsec == 1
    _, _, tw, th, tcol, tbgtype, tdsize = struct.unpack_from("<4sIHHHHI", ts, 16)
    assert (tw, th, tcol, tdsize) == (256, 256, 0, 2048)
    nscr_out = (
        struct.pack("<4sHHIHH", b"RCSN", ts_bom, ts_ver, 16 + 20 + 2048, 16, 1)
        + struct.pack("<4sIHHHHI", b"NRCS", 20 + 2048, 256, 256, 0, tbgtype, 2048)
        + scr_data
    )

    # Build NCLR from O2 template
    assert tc[:4] == b"RLCN"
    tp_magic, _, tp_fmt, _, tp_dsize, tp_off = struct.unpack_from("<4sIIIII", tc, 16)
    assert tp_magic == b"TTLP" and tp_fmt == 3 and tp_dsize == 512 and len(tc) == 24 + tp_off + 512
    nclr_out = bytearray(tc)
    nclr_out[24 + tp_off : 24 + tp_off + 512] = pal_data

    return lz77_compress(ncgr_out), lz77_compress(nscr_out), lz77_compress(bytes(nclr_out))


def clear_bg_ncgr_nscr(ncgr_raw: bytes, nscr_raw: bytes) -> tuple[bytes, bytes]:
    """Zero out tile pixels in NCGR and all screen entries in NSCR while preserving headers."""
    g = bytearray(decompress_auto(ncgr_raw))
    assert g[:4] == b"RGCN" and g[16:20] == b"RAHC"
    tile_dsize, doff = struct.unpack_from("<II", g, 40)
    assert doff == 24 and 48 + tile_dsize <= len(g)
    g[48 : 48 + tile_dsize] = bytes(tile_dsize)

    s = bytearray(decompress_auto(nscr_raw))
    assert s[:4] == b"RCSN" and s[16:20] == b"NRCS"
    scr_dsize = struct.unpack_from("<I", s, 32)[0]
    assert 36 + scr_dsize <= len(s)
    s[36 : 36 + scr_dsize] = bytes(scr_dsize)
    return lz77_compress(bytes(g)), lz77_compress(bytes(s))


def convert_lvsel_bg_b_o1_to_o2(
    ncgr_raw: bytes,
    nscr_raw: bytes,
    nclr_raw: bytes,
    tpl_ncgr_raw: bytes,
    tpl_nscr_raw: bytes,
    tpl_nclr_raw: bytes,
) -> tuple[bytes, bytes, bytes]:
    """Port O1 4bpp 256x256 l_s_bg_02 onto O2 lvsel_bg_b with palette banks 0..2 shifted to 8..10.

    O2 lvsel_bg_b.NCLR_ (16 banks, 512 B; banks 14..15 reserved by UI) is preserved as the base,
    O1 banks 0..2 are copied into banks 8..10, and every O1 NSCR entry's palette index (+8) is shifted.
    """
    g = decompress_auto(ncgr_raw)
    s = decompress_auto(nscr_raw)
    c = decompress_auto(nclr_raw)
    tg = decompress_auto(tpl_ncgr_raw)
    ts = decompress_auto(tpl_nscr_raw)
    tc = decompress_auto(tpl_nclr_raw)

    # Source NCGR (4bpp)
    assert g[:4] == b"RGCN" and struct.unpack_from("<H", g, 12)[0] == 16
    smagic, _, h_tiles, w_tiles, fmt, _, _, tile_dsize, doff = struct.unpack_from("<4sIHHIIIII", g, 16)
    assert smagic == b"RAHC" and fmt == 3 and doff == 24 and tile_dsize % 32 == 0, (
        f"Unexpected O1 4bpp RAHC: {smagic!r}, fmt={fmt}, dsize={tile_dsize}"
    )
    tile_data = g[48 : 48 + tile_dsize]
    num_tiles = tile_dsize // 32

    # Source NSCR (256x256, col=0; palette indices must be in 0..2)
    assert s[:4] == b"RCSN" and struct.unpack_from("<H", s, 12)[0] == 16
    nsmagic, _, sw, sh, scol, _, sdsize = struct.unpack_from("<4sIHHHHI", s, 16)
    assert nsmagic == b"NRCS" and (sw, sh, scol, sdsize) == (256, 256, 0, 2048), (
        f"Unexpected O1 4bpp NRCS: {nsmagic!r}, {(sw, sh, scol, sdsize)}"
    )
    shifted_entries: list[int] = []
    for e in struct.unpack_from("<1024H", s, 36):
        assert (e & 0x3FF) < num_tiles, f"NSCR tile index {e & 0x3FF} >= {num_tiles}"
        pal_idx = e >> 12
        assert 0 <= pal_idx <= 2, f"l_s_bg_02.NSCR_ palette index {pal_idx} outside 0..2"
        shifted_entries.append((e & 0x0FFF) | ((pal_idx + 8) << 12))
    scr_data = struct.pack("<1024H", *shifted_entries)

    # Source NCLR (512 B; banks 0..2 = first 96 B)
    assert c[:4] == b"RLCN"
    pmagic, _, pfmt, _, pdsize, poff = struct.unpack_from("<4sIIIII", c, 16)
    assert pmagic == b"TTLP" and pfmt == 3 and pdsize == 512, f"Unexpected O1 TTLP: fmt={pfmt}, dsize={pdsize}"
    src_banks_0_2 = c[24 + poff : 24 + poff + 3 * 32]

    # Build NCGR from O2 template
    t_magic, t_bom, t_ver, _, t_hlen, t_nsec = struct.unpack_from("<4sHHIHH", tg, 0)
    assert t_magic == b"RGCN" and t_hlen == 16 and t_nsec in (1, 2)
    t_smagic, t_ssize, _, _, t_fmt, t_map, t_tiled, t_dsize, t_doff = struct.unpack_from("<4sIHHIIIII", tg, 16)
    assert t_smagic == b"RAHC" and t_fmt == 3 and t_doff == 24 and tile_dsize <= t_dsize, (
        f"O1 tile_dsize {tile_dsize} exceeds O2 template {t_dsize}"
    )
    cpos = b""
    if t_nsec == 2:
        cpos_off = 16 + t_ssize
        assert tg[cpos_off : cpos_off + 4] == b"SOPC" and struct.unpack_from("<I", tg, cpos_off + 4)[0] == 16
        cpos = tg[cpos_off : cpos_off + 12] + struct.pack("<HH", w_tiles, h_tiles)
    rahc_ssize = 32 + tile_dsize
    ncgr_fsize = 16 + rahc_ssize + len(cpos)
    ncgr_out = (
        struct.pack("<4sHHIHH", b"RGCN", t_bom, t_ver, ncgr_fsize, 16, t_nsec)
        + struct.pack("<4sIHHIIIII", b"RAHC", rahc_ssize, h_tiles, w_tiles, 3, t_map, t_tiled, tile_dsize, 24)
        + tile_data
        + cpos
    )
    assert len(ncgr_out) == ncgr_fsize

    # Build NSCR from O2 template
    ts_magic, ts_bom, ts_ver, _, ts_hlen, ts_nsec = struct.unpack_from("<4sHHIHH", ts, 0)
    assert ts_magic == b"RCSN" and ts_hlen == 16 and ts_nsec == 1
    _, _, tw, th, tcol, tbgtype, tdsize = struct.unpack_from("<4sIHHHHI", ts, 16)
    assert (tw, th, tcol, tdsize) == (256, 256, 0, 2048)
    nscr_out = (
        struct.pack("<4sHHIHH", b"RCSN", ts_bom, ts_ver, 16 + 20 + 2048, 16, 1)
        + struct.pack("<4sIHHHHI", b"NRCS", 20 + 2048, 256, 256, 0, tbgtype, 2048)
        + scr_data
    )

    # Build NCLR from O2 template (preserve all 16 banks incl. 14..15; overwrite banks 8..10 with O1 0..2)
    assert tc[:4] == b"RLCN"
    tp_magic, _, tp_fmt, _, tp_dsize, tp_off = struct.unpack_from("<4sIIIII", tc, 16)
    assert tp_magic == b"TTLP" and tp_dsize == 512 and len(tc) == 24 + tp_off + 512, (
        f"Unexpected O2 lvsel_bg_b TTLP: fmt={tp_fmt}, dsize={tp_dsize}"
    )
    nclr_out = bytearray(tc)
    nclr_out[24 + tp_off + 8 * 32 : 24 + tp_off + 11 * 32] = src_banks_0_2

    return lz77_compress(ncgr_out), lz77_compress(nscr_out), lz77_compress(bytes(nclr_out))


def clear_bg_nscr_and_tile0(ncgr_raw: bytes, nscr_raw: bytes) -> tuple[bytes, bytes]:
    """Clear all NSCR tilemap entries to 0x0000 and guarantee NCGR tile 0 (32 B) is 0x00."""
    g = bytearray(decompress_auto(ncgr_raw))
    assert g[:4] == b"RGCN" and g[16:20] == b"RAHC"
    fmt = struct.unpack_from("<I", g, 28)[0]
    tile_dsize, doff = struct.unpack_from("<II", g, 40)
    assert fmt == 3 and doff == 24 and tile_dsize >= 32 and 48 + tile_dsize <= len(g)
    if g[48:80] != bytes(32):
        g[48:80] = bytes(32)

    s = bytearray(decompress_auto(nscr_raw))
    assert s[:4] == b"RCSN" and s[16:20] == b"NRCS"
    scr_dsize = struct.unpack_from("<I", s, 32)[0]
    assert 36 + scr_dsize <= len(s)
    s[36 : 36 + scr_dsize] = bytes(scr_dsize)
    return lz77_compress(bytes(g)), lz77_compress(bytes(s))


def build_lvsel_rock_bg_t2(rock_ntft_raw: bytes, rock_ntfp_raw: bytes) -> tuple[bytes, bytes]:
    """Expand O1 128x64 4bpp m_s_rock onto left half of 256x64 8bpp lvsel_bg_t2 (right half transparent)."""
    src_tex = decompress_auto(rock_ntft_raw)
    src_pal = decompress_auto(rock_ntfp_raw)
    assert len(src_tex) == 4096, f"Expected 4096 B m_s_rock.ntft_, got {len(src_tex)}"
    assert len(src_pal) == 32, f"Expected 32 B m_s_rock.ntfp_, got {len(src_pal)}"

    out_tex = bytearray(256 * 64)
    for y in range(64):
        src_row = y * 64
        dst_row = y * 256
        for bx in range(64):
            b = src_tex[src_row + bx]
            out_tex[dst_row + bx * 2] = b & 0x0F
            out_tex[dst_row + bx * 2 + 1] = (b >> 4) & 0x0F

    out_pal = src_pal + bytes(512 - 32)
    return lz77_compress(bytes(out_tex)), lz77_compress(out_pal)


def build_lvsel_chr_ntft_ntfp(
    ncgr_raw: bytes,
    nscr_raw: bytes,
    nclr_raw: bytes,
    dx: int = 20,
) -> tuple[bytes, bytes]:
    """Decode O1 m_s_{0..3} 8bpp BG (with H/V-flip), shift +dx px into 256x256 linear ntft (y>=192 clear), + 512 B ntfp."""
    src_buf = decode_8bpp_bg_256x256(decompress_auto(ncgr_raw), decompress_auto(nscr_raw))
    out_tex = bytearray(256 * 256)
    for y in range(192):
        if dx >= 0:
            if dx < 256:
                out_tex[y * 256 + dx : y * 256 + 256] = src_buf[y * 256 : y * 256 + (256 - dx)]
        else:
            if -dx < 256:
                out_tex[y * 256 : y * 256 + (256 + dx)] = src_buf[y * 256 - dx : y * 256 + 256]

    c = decompress_auto(nclr_raw)
    assert c[:4] == b"RLCN"
    pmagic, _, _, _, pdsize, poff = struct.unpack_from("<4sIIIII", c, 16)
    assert pmagic == b"TTLP" and pdsize >= 512
    out_pal = c[24 + poff : 24 + poff + 512]
    assert len(out_pal) == 512
    return lz77_compress(bytes(out_tex)), lz77_compress(out_pal)


def patch_o1_lvsel_and_menu_fg(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> None:
    """Track B finalization: restore main menu stairs/hill fg, port O1 lvsel top/btm BGs, clear obi & 2D legs, rock, and 3D chars."""
    # 1. Restore main menu 3D stairs/hill foreground: 1:1 replace with O1 dote.{ntft_,ntfp_} (256x64 8bpp)
    dote_ntft = decompress_auto(r1_files["data/3d/menu/dote.ntft_"])
    dote_ntfp = decompress_auto(r1_files["data/3d/menu/dote.ntfp_"])
    assert len(dote_ntft) == 16384 and len(dote_ntfp) == 512
    assert struct.unpack_from("<H", dote_ntfp, 0)[0] == 0x03E0, "O1 dote.ntfp_ pal[0] != 0x03E0"
    assert len(decompress_auto(r2_files["data/3d/menu/top_bg_t2.ntft_"])) == 16384
    assert len(decompress_auto(r2_files["data/3d/menu/top_bg_t2.ntfp_"])) == 512
    r2_files["data/3d/menu/top_bg_t2.ntft_"] = lz77_compress(dote_ntft)
    r2_files["data/3d/menu/top_bg_t2.ntfp_"] = lz77_compress(dote_ntfp)

    # 2. Difficulty select top BG (4bpp, JP/KR auto-branched via r1_files)
    lvsel_ncgr, lvsel_nscr, lvsel_nclr = convert_4bpp_bg_to_o2_template(
        r1_files["data/2d/bg/l_s_bg_01.NCGR_"],
        r1_files["data/2d/bg/l_s_bg_01.NSCR_"],
        r1_files["data/2d/bg/l_s_bg_01.NCLR_"],
        r2_files["data/2d/menu/lvsel_bg_t.NCGR_"],
        r2_files["data/2d/menu/lvsel_bg_t.NSCR_"],
        r2_files["data/2d/menu/lvsel_bg_t.NCLR_"],
    )
    r2_files["data/2d/menu/lvsel_bg_t.NCGR_"] = lvsel_ncgr
    r2_files["data/2d/menu/lvsel_bg_t.NSCR_"] = lvsel_nscr
    r2_files["data/2d/menu/lvsel_bg_t.NCLR_"] = lvsel_nclr

    # 2b. Difficulty select bottom BG (Sub BG, O1 l_s_bg_02 banks 0..2 -> 8..10, O2 banks 14..15 preserved)
    lvsel_b_ncgr, lvsel_b_nscr, lvsel_b_nclr = convert_lvsel_bg_b_o1_to_o2(
        r1_files["data/2d/bg/l_s_bg_02.NCGR_"],
        r1_files["data/2d/bg/l_s_bg_02.NSCR_"],
        r1_files["data/2d/bg/l_s_bg_02.NCLR_"],
        r2_files["data/2d/menu/lvsel_bg_b.NCGR_"],
        r2_files["data/2d/menu/lvsel_bg_b.NSCR_"],
        r2_files["data/2d/menu/lvsel_bg_b.NCLR_"],
    )
    r2_files["data/2d/menu/lvsel_bg_b.NCGR_"] = lvsel_b_ncgr
    r2_files["data/2d/menu/lvsel_bg_b.NSCR_"] = lvsel_b_nscr
    r2_files["data/2d/menu/lvsel_bg_b.NCLR_"] = lvsel_b_nclr

    # 2c. Clear difficulty select bottom-left 2D leg layer (data/2d/menu/lvsel_chr0{0..3}_0, NOT 3d/)
    for i in range(4):
        leg_ncgr, leg_nscr = clear_bg_nscr_and_tile0(
            r2_files[f"data/2d/menu/lvsel_chr0{i}_0.NCGR_"],
            r2_files[f"data/2d/menu/lvsel_chr0{i}_0.NSCR_"],
        )
        r2_files[f"data/2d/menu/lvsel_chr0{i}_0.NCGR_"] = leg_ncgr
        r2_files[f"data/2d/menu/lvsel_chr0{i}_0.NSCR_"] = leg_nscr

    # 3. Clear difficulty select top-left red banner (lvsel_bg_obi)
    obi_ncgr, obi_nscr = clear_bg_ncgr_nscr(
        r2_files["data/2d/menu/lvsel_bg_obi.NCGR_"],
        r2_files["data/2d/menu/lvsel_bg_obi.NSCR_"],
    )
    r2_files["data/2d/menu/lvsel_bg_obi.NCGR_"] = obi_ncgr
    r2_files["data/2d/menu/lvsel_bg_obi.NSCR_"] = obi_nscr

    # 4. Difficulty select bottom-left rock (O1 m_s_rock 128x64 4bpp -> O2 lvsel_bg_t2 256x64 8bpp left half)
    assert len(decompress_auto(r2_files["data/3d/menu/lvsel_bg_t2.ntft_"])) == 16384
    assert len(decompress_auto(r2_files["data/3d/menu/lvsel_bg_t2.ntfp_"])) == 512
    rock_ntft, rock_ntfp = build_lvsel_rock_bg_t2(
        r1_files["data/3d/menu/m_s_rock.ntft_"],
        r1_files["data/3d/menu/m_s_rock.ntfp_"],
    )
    r2_files["data/3d/menu/lvsel_bg_t2.ntft_"] = rock_ntft
    r2_files["data/3d/menu/lvsel_bg_t2.ntfp_"] = rock_ntfp

    # 5. Difficulty select right 2D characters (O1 m_s_{0..3} + stgsel_bg.NCLR_ -> lvsel_chr0{0..3}_0)
    stgsel_nclr = r1_files["data/2d/bg/stgsel_bg.NCLR_"]
    for i in range(4):
        assert len(decompress_auto(r2_files[f"data/3d/menu/lvsel_chr0{i}_0.ntft_"])) == 65536
        assert len(decompress_auto(r2_files[f"data/3d/menu/lvsel_chr0{i}_0.ntfp_"])) == 512
        chr_ntft, chr_ntfp = build_lvsel_chr_ntft_ntfp(
            r1_files[f"data/2d/bg/m_s_{i}.NCGR_"],
            r1_files[f"data/2d/bg/m_s_{i}.NSCR_"],
            stgsel_nclr,
            dx=20,
        )
        r2_files[f"data/3d/menu/lvsel_chr0{i}_0.ntft_"] = chr_ntft
        r2_files[f"data/3d/menu/lvsel_chr0{i}_0.ntfp_"] = chr_ntfp


# ---------------------------------------------------------------------------
# Track C (#9, #2, #6): lvsel_btn duplicate label, saving BG, replay_mgr2 icons
# ---------------------------------------------------------------------------

LVSEL_BTN_CELL22_OFF = 0x190
LVSEL_BTN_DEC_SIZE = 1401


def hide_lvsel_btn_duplicate_label(ncer_raw: bytes) -> bytes:
    """#9: Hide the duplicated bottom '難易度を 選ぶべし' label (Cell 22) in lvsel_btn.NCER_."""
    dec = bytearray(decompress_auto(ncer_raw))
    assert len(dec) == LVSEL_BTN_DEC_SIZE, f"lvsel_btn.NCER_ unexpected size: {len(dec)}"
    magic, _, _, _, hlen, nsec = struct.unpack_from("<4sHHIHH", dec, 0)
    assert magic == b"RECN" and hlen == 16 and nsec >= 1, f"Unexpected NCER header: {magic!r}"
    smagic, _, num_cells, cell_type, bank_off = struct.unpack_from("<4sIHHI", dec, 16)
    assert smagic == b"KBEC", f"Unexpected CEBK magic: {smagic!r}"
    assert num_cells > 22, f"Expected > 22 cells in lvsel_btn.NCER_, got {num_cells}"
    cell_stride = 16 if cell_type == 1 else 8
    cell22_off = 16 + 8 + bank_off + 22 * cell_stride
    assert cell22_off == LVSEL_BTN_CELL22_OFF, f"Expected Cell 22 header at 0x190, got {hex(cell22_off)}"
    num_oam = struct.unpack_from("<H", dec, cell22_off)[0]
    assert num_oam == 15, f"Expected Cell 22 num_oam == 15, got {num_oam}"
    struct.pack_into("<H", dec, cell22_off, 0)
    return lz77_compress(bytes(dec))


def invert_loading_nclr_for_white(nclr_raw: bytes) -> bytes:
    """#2: Build saving_w.NCLR_ from O1 loading.NCLR_ by inverting RGB555 of colors 1..15."""
    dec = bytearray(decompress_auto(nclr_raw))
    ppos = dec.find(b"TTLP")
    assert ppos >= 0, "Missing PLTT in loading.NCLR_"
    _, _, pal_sz, poff = struct.unpack_from("<IIII", dec, ppos + 8)
    base = ppos + 8 + poff
    assert pal_sz >= 32, f"loading.NCLR_ PLTT too small: {pal_sz}"
    for i in range(1, 16):
        c = struct.unpack_from("<H", dec, base + i * 2)[0]
        r, g, b = c & 31, (c >> 5) & 31, (c >> 10) & 31
        struct.pack_into("<H", dec, base + i * 2, (31 - r) | ((31 - g) << 5) | ((31 - b) << 10))
    cols = struct.unpack_from("<16H", dec, base)
    assert cols[0] == 0x03E0, f"saving_w.NCLR_ col[0] expected 0x03E0, got 0x{cols[0]:04X}"
    assert cols[1] == 0x7FFF, f"saving_w.NCLR_ col[1] expected 0x7FFF, got 0x{cols[1]:04X}"
    assert cols[15] == 0x0000, f"saving_w.NCLR_ col[15] expected 0x0000, got 0x{cols[15]:04X}"
    return lz77_compress(bytes(dec))


def patch_o1_saving_bg(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> None:
    """#2: O1 loading BG -> O2 saving (black, 1:1) and saving_w (white, inverted palette)."""
    for ext in ("NCGR_", "NCLR_", "NSCR_"):
        src = f"data/2d/bg/loading.{ext}"
        assert src in r1_files and f"data/2d/bg/saving.{ext}" in r2_files
        r2_files[f"data/2d/bg/saving.{ext}"] = r1_files[src]
    for ext in ("NCGR_", "NSCR_"):
        assert f"data/2d/bg/saving_w.{ext}" in r2_files
        r2_files[f"data/2d/bg/saving_w.{ext}"] = r1_files[f"data/2d/bg/loading.{ext}"]
    r2_files["data/2d/bg/saving_w.NCLR_"] = invert_loading_nclr_for_white(r1_files["data/2d/bg/loading.NCLR_"])


REPLAY_MGR2_W = 128
REPLAY_MGR2_H = 512
REPLAY_MGR2_ICON_X0 = 1
REPLAY_MGR2_ICON_W = 26
REPLAY_MGR2_ICON_H = 24


def _crop_o1_hk_face(cw: int, ch: int, px_ci: bytearray) -> tuple[int, int, int, int]:
    """Face crop (same rule as hiscr_char: top ~78% non-transparent bbox), trimmed to the 26:24 aspect."""
    crop_h = min(ch, max(32, int(ch * 0.78)))
    nxs = [x for y in range(crop_h) for x in range(cw) if px_ci[y * cw + x] != 0]
    nys = [y for y in range(crop_h) for x in range(cw) if px_ci[y * cw + x] != 0]
    x0, x1 = min(nxs), max(nxs) + 1
    y0, y1 = min(nys), max(nys) + 1
    sw, sh = x1 - x0, y1 - y0
    target = REPLAY_MGR2_ICON_W / REPLAY_MGR2_ICON_H
    if sw / sh > target:
        nw = max(1, int(round(sh * target)))
        x0 += (sw - nw) // 2
        x1 = x0 + nw
    else:
        nh = max(1, int(round(sw / target)))
        y1 = y0 + nh  # keep the top (head), trim the bottom
    return x0, y0, x1, y1


def build_replay_mgr2_icon(
    ncgr_raw: bytes,
    nclr_raw: bytes,
    ncer_raw: bytes,
    pal_rgb: list[tuple[int, int, int]],
    cache: dict,
    *,
    fit_full: bool = False,
) -> list[int]:
    """Render one O1 hk/sXX portrait into a 26x24 list of replay_mgr2 palette indices (0 = transparent)."""
    cw, ch, px_ci, px_pal, hk_cols = _render_o1_hk_indexed_cell0(ncgr_raw, nclr_raw, ncer_raw)
    dw, dh = REPLAY_MGR2_ICON_W, REPLAY_MGR2_ICON_H
    if fit_full:
        # Full non-transparent bbox (crop_h=1.0), aspect-preserving fit inside 26x24 (0px horizontal trim)
        nxs = [x for y in range(ch) for x in range(cw) if px_ci[y * cw + x] != 0]
        nys = [y for y in range(ch) for x in range(cw) if px_ci[y * cw + x] != 0]
        x0, x1 = min(nxs), max(nxs) + 1
        y0, y1 = min(nys), max(nys) + 1
        sw, sh = x1 - x0, y1 - y0
        rw, rh = _fit_size(sw, sh, dw, dh)
        dst_ox = (dw - rw) // 2
        dst_oy = (dh - rh) // 2
    else:
        x0, y0, x1, y1 = _crop_o1_hk_face(cw, ch, px_ci)
        sw, sh = x1 - x0, y1 - y0
        rw, rh = dw, dh
        dst_ox, dst_oy = 0, 0
    # Premultiplied RGBA source over the crop
    src = []
    for y in range(y0, y1):
        for x in range(x0, x1):
            ci = px_ci[y * cw + x]
            if ci:
                r, g, b = bgr555_to_rgb(hk_cols[px_pal[y * cw + x] * 16 + ci])
                src.append((float(r), float(g), float(b), 1.0))
            else:
                src.append((0.0, 0.0, 0.0, 0.0))
    out = [0] * (dw * dh)
    sx_scale, sy_scale = sw / rw, sh / rh
    for dy in range(rh):
        fy = (dy + 0.5) * sy_scale - 0.5
        ya = max(0, min(sh - 1, int(math.floor(fy))))
        yb = min(sh - 1, ya + 1)
        wy = max(0.0, min(1.0, fy - ya))
        for dx in range(rw):
            fx = (dx + 0.5) * sx_scale - 0.5
            xa = max(0, min(sw - 1, int(math.floor(fx))))
            xb = min(sw - 1, xa + 1)
            wx = max(0.0, min(1.0, fx - xa))
            acc = [0.0, 0.0, 0.0, 0.0]
            for (sx, sy, wgt) in (
                (xa, ya, (1 - wx) * (1 - wy)),
                (xb, ya, wx * (1 - wy)),
                (xa, yb, (1 - wx) * wy),
                (xb, yb, wx * wy),
            ):
                p = src[sy * sw + sx]
                for k in range(4):
                    acc[k] += p[k] * wgt
            a = acc[3]
            if a < 0.5:
                continue
            r, g, b = int(acc[0] / a + 0.5), int(acc[1] / a + 0.5), int(acc[2] / a + 0.5)
            key = (r >> 2, g >> 2, b >> 2)
            q = cache.get(key)
            if q is None:
                best_d = 10**12
                q = 1
                for ci in range(1, 256):
                    pr, pg, pb = pal_rgb[ci]
                    d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
                    if d < best_d:
                        best_d, q = d, ci
                cache[key] = q
            out[(dst_oy + dy) * dw + (dst_ox + dx)] = q
    return out


def patch_replay_mgr2_icons(
    ntft_raw: bytes, ntfp_raw: bytes, r1_hk_assets: dict[int, tuple[bytes, bytes, bytes]]
) -> bytes:
    """
    #6: Replace O2 replay_mgr2.ntft_ (128x512 8bpp) song icons idx 0..14 with O1 hk/s01..s15 faces.

    Icon cell for song_idx i: x=1..26, y=i*24..i*24+23. song_idx 15..18 (y=360..455) and x>=27 untouched.
    """
    ntft = bytearray(decompress_auto(ntft_raw))
    ntfp = decompress_auto(ntfp_raw)
    assert len(ntft) == REPLAY_MGR2_W * REPLAY_MGR2_H == 65536, f"replay_mgr2.ntft_ unexpected size: {len(ntft)}"
    assert len(ntfp) == 512, f"replay_mgr2.ntfp_ unexpected size: {len(ntfp)}"
    pal_rgb = [bgr555_to_rgb(c) for c in struct.unpack_from("<256H", ntfp, 0)]
    cache: dict = {}
    for st, (ncgr_raw, nclr_raw, ncer_raw) in sorted(r1_hk_assets.items()):
        assert 1 <= st <= 15
        icon = build_replay_mgr2_icon(ncgr_raw, nclr_raw, ncer_raw, pal_rgb, cache, fit_full=(st == 15))
        oy = (st - 1) * REPLAY_MGR2_ICON_H
        for dy in range(REPLAY_MGR2_ICON_H):
            row = (oy + dy) * REPLAY_MGR2_W + REPLAY_MGR2_ICON_X0
            ntft[row : row + REPLAY_MGR2_ICON_W] = bytes(icon[dy * REPLAY_MGR2_ICON_W : (dy + 1) * REPLAY_MGR2_ICON_W])
    return lz77_compress(bytes(ntft))


# --- Track E: Main menu rank plate (top_rank) & Rank screen (rank_bg_t1..13, rank_bg_b1..2, rank_plate01..02) ---

O1_RANK_NAME_X = 120  # O1 ARM9 0x0205B540: mov r0, #0x78000 (120.0)
O1_RANK_NAME_Y = 72   # O1 ARM9 0x0205B54C: mov r0, #0x48000 (72.0)


def _bgr555_dist2(c1: int, c2: int) -> int:
    r1, g1, b1 = (c1 & 31), ((c1 >> 5) & 31), ((c1 >> 10) & 31)
    r2, g2, b2 = (c2 & 31), ((c2 >> 5) & 31), ((c2 >> 10) & 31)
    return (r1 - r2) ** 2 + (g1 - g2) ** 2 + (b1 - b2) ** 2


def _parse_nitro_chunks(data: bytes) -> dict[bytes, bytes]:
    chunks: dict[bytes, bytes] = {}
    off = 16
    while off + 8 <= len(data):
        magic = data[off : off + 4]
        sz = struct.unpack_from("<I", data, off + 4)[0]
        chunks[magic] = data[off + 8 : off + sz]
        off += sz
    return chunks


def build_o1_top_rank_texture(o1_ntft_raw: bytes, o1_ntfp_raw: bytes) -> tuple[bytes, bytes]:
    """Build O2 data/3d/menu/top_rank.{ntft_,ntfp_} (128x512 8bpp, 13 cells 116x31) from O1 rank_level (128x512 4bpp).

    Each O1 cell i (0..11, 128x32) is aspect-preserving downscaled into O2's active area 115x29
    (x=1..115, y=31*i+1..31*i+29). Defensive slot 12 duplicates cell 11 (max rank).
    """
    sw, sh, src_idx, cols = decode_ntft(o1_ntft_raw, o1_ntfp_raw, 128)
    assert (sw, sh) == (128, 512) and len(cols) == 16, f"Unexpected O1 rank_level: {sw}x{sh}, cols={len(cols)}"
    assert cols[0] == 0x03E0, f"Unexpected O1 rank_level pal[0]: 0x{cols[0]:04X}"

    pal_rgb = [bgr555_to_rgb(c) for c in cols]
    out_ntft = bytearray(128 * 512)

    dst_w, dst_h = 115, 29  # O2 active slot box: x=1..115, y=31*i+1..31*i+29 (aspect 128/32=4.0 -> 115x29)
    cache: dict[tuple[int, int, int], int] = {}

    def resample_cell(cell_idx: int) -> bytearray:
        y0 = cell_idx * 32
        cell_px = bytearray(dst_w * dst_h)
        for dy in range(dst_h):
            sy0 = dy * 32.0 / dst_h
            sy1 = (dy + 1) * 32.0 / dst_h
            iy0 = int(sy0)
            iy1 = min(32, int(math.ceil(sy1)))
            for dx in range(dst_w):
                sx0 = dx * 128.0 / dst_w
                sx1 = (dx + 1) * 128.0 / dst_w
                ix0 = int(sx0)
                ix1 = min(128, int(math.ceil(sx1)))
                ar = ag = ab = aa = tw = 0.0
                for sy in range(iy0, iy1):
                    wy = min(sy + 1.0, sy1) - max(float(sy), sy0)
                    row_off = (y0 + sy) * 128
                    for sx in range(ix0, ix1):
                        wx = min(sx + 1.0, sx1) - max(float(sx), sx0)
                        w = wx * wy
                        tw += w
                        ci = src_idx[row_off + sx]
                        if ci != 0:
                            r, g, b = pal_rgb[ci]
                            ar += r * w
                            ag += g * w
                            ab += b * w
                            aa += w
                if tw <= 0.0 or aa / tw < 0.5:
                    continue
                r = int(ar / aa + 0.5)
                g = int(ag / aa + 0.5)
                b = int(ab / aa + 0.5)
                key = (r >> 2, g >> 2, b >> 2)
                q = cache.get(key)
                if q is None:
                    best_d = 10**12
                    q = 1
                    for ci in range(1, 16):
                        pr, pg, pb = pal_rgb[ci]
                        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
                        if d < best_d:
                            best_d, q = d, ci
                    cache[key] = q
                cell_px[dy * dst_w + dx] = q
        return cell_px

    cells = [resample_cell(i) for i in range(12)]
    cells.append(cells[11])  # defensive slot 12 = max rank (cell 11)

    for slot, cpx in enumerate(cells):
        oy = slot * 31 + 1
        for dy in range(dst_h):
            dst_off = (oy + dy) * 128 + 1
            out_ntft[dst_off : dst_off + dst_w] = cpx[dy * dst_w : (dy + 1) * dst_w]

    ntfp_512 = struct.pack("<16H", *cols) + bytes(512 - 32)
    return lz77_compress(bytes(out_ntft)), lz77_compress(ntfp_512)


def build_o1_rank_plates(o1_ntft_raw: bytes, o1_ntfp_raw: bytes) -> tuple[bytes, bytes, bytes, bytes]:
    """Build O2 data/3d/menu/rank_plate01..02.{ntft_,ntfp_} (256x512 8bpp, 256x70 cells) from O1 rank_level.

    rank_plate01 holds cells 0..6; rank_plate02 holds cells 7..11 + defensive slot 12 (cell 11 duplicate).
    Each O1 128x32 cell is centered 1:1 (x=64..191, y=slot*70+19..slot*70+50) matching O1's native 128x32 quad size.
    """
    sw, sh, src_idx, cols = decode_ntft(o1_ntft_raw, o1_ntfp_raw, 128)
    assert (sw, sh) == (128, 512) and len(cols) == 16
    assert cols[0] == 0x03E0

    ntfp_512 = struct.pack("<16H", *cols) + bytes(512 - 32)
    ntfp_c = lz77_compress(ntfp_512)

    def pack_sheet(cell_ids: list[int]) -> bytes:
        out = bytearray(256 * 512)
        for slot, cid in enumerate(cell_ids):
            oy = slot * 70 + 19  # (70 - 32) // 2 = 19
            ox = 64              # (256 - 128) // 2 = 64
            for dy in range(32):
                src_off = (cid * 32 + dy) * 128
                dst_off = (oy + dy) * 256 + ox
                out[dst_off : dst_off + 128] = src_idx[src_off : src_off + 128]
        return lz77_compress(bytes(out))

    p1_c = pack_sheet([0, 1, 2, 3, 4, 5, 6])
    p2_c = pack_sheet([7, 8, 9, 10, 11, 11])
    return p1_c, ntfp_c, p2_c, ntfp_c


def _build_4bpp_bg_from_o2_templates(
    tile_data: bytes,
    scr_entries_256x192: list[int],
    pal_256: list[int],
    tpl_ncgr_raw: bytes,
    tpl_nscr_raw: bytes,
    tpl_nclr_raw: bytes,
) -> tuple[bytes, bytes, bytes]:
    """Pack 4bpp tile/screen/palette data into O2 NCGR/NSCR/NCLR templates (supports 256x192 and 256x256 NSCR)."""
    tg = decompress_auto(tpl_ncgr_raw)
    ts = decompress_auto(tpl_nscr_raw)
    tc = decompress_auto(tpl_nclr_raw)

    assert len(tile_data) % 32 == 0 and len(tile_data) < 32768, f"4bpp tile data {len(tile_data)} B >= 32 KB"
    num_tiles = len(tile_data) // 32
    assert len(scr_entries_256x192) == 768
    assert all((e & 0x3FF) < num_tiles for e in scr_entries_256x192)
    assert len(pal_256) == 256

    # NCGR
    t_magic, t_bom, t_ver, _, t_hlen, t_nsec = struct.unpack_from("<4sHHIHH", tg, 0)
    assert t_magic == b"RGCN" and t_hlen == 16 and t_nsec in (1, 2)
    t_smagic, t_ssize, _, _, t_fmt, t_map, t_tiled, _, t_doff = struct.unpack_from("<4sIHHIIIII", tg, 16)
    assert t_smagic == b"RAHC" and t_fmt == 3 and t_doff == 24
    if num_tiles % 32 == 0:
        h_tiles, w_tiles = num_tiles // 32, 32
    else:
        h_tiles, w_tiles = 1, num_tiles
    cpos = b""
    if t_nsec == 2:
        cpos_off = 16 + t_ssize
        assert tg[cpos_off : cpos_off + 4] == b"SOPC" and struct.unpack_from("<I", tg, cpos_off + 4)[0] == 16
        cpos = tg[cpos_off : cpos_off + 12] + struct.pack("<HH", w_tiles, h_tiles)
    rahc_ssize = 32 + len(tile_data)
    ncgr_fsize = 16 + rahc_ssize + len(cpos)
    ncgr_out = (
        struct.pack("<4sHHIHH", b"RGCN", t_bom, t_ver, ncgr_fsize, 16, t_nsec)
        + struct.pack("<4sIHHIIIII", b"RAHC", rahc_ssize, h_tiles, w_tiles, 3, t_map, t_tiled, len(tile_data), 24)
        + tile_data
        + cpos
    )
    assert len(ncgr_out) == ncgr_fsize

    # NSCR (preserve O2 template height: 192 -> 768 entries, 256 -> 1024 entries)
    ts_magic, ts_bom, ts_ver, _, ts_hlen, ts_nsec = struct.unpack_from("<4sHHIHH", ts, 0)
    assert ts_magic == b"RCSN" and ts_hlen == 16 and ts_nsec == 1
    _, _, tw, th, tcol, tbgtype, tdsize = struct.unpack_from("<4sIHHHHI", ts, 16)
    assert tw == 256 and th in (192, 256) and tcol == 0 and tdsize == tw * th // 32
    if th == 256:
        scr_entries = scr_entries_256x192 + [0] * 256
    else:
        scr_entries = scr_entries_256x192
    nscr_out = (
        struct.pack("<4sHHIHH", b"RCSN", ts_bom, ts_ver, 16 + 20 + tdsize, 16, 1)
        + struct.pack("<4sIHHHHI", b"NRCS", 20 + tdsize, tw, th, 0, tbgtype, tdsize)
        + struct.pack(f"<{len(scr_entries)}H", *scr_entries)
    )

    # NCLR
    assert tc[:4] == b"RLCN"
    tp_magic, _, tp_fmt, _, tp_dsize, tp_off = struct.unpack_from("<4sIIIII", tc, 16)
    assert tp_magic == b"TTLP" and tp_fmt == 3 and tp_dsize == 512 and len(tc) == 24 + tp_off + 512
    nclr_out = bytearray(tc)
    nclr_out[24 + tp_off : 24 + tp_off + 512] = struct.pack("<256H", *pal_256)

    return lz77_compress(ncgr_out), lz77_compress(nscr_out), lz77_compress(bytes(nclr_out))


def build_o1_rank_bg_top(
    o1_bg1_ncgr: bytes,
    o1_bg1_nclr: bytes,
    o1_bg1_nscr: bytes,
    o1_rn_ncgr: bytes,
    o1_rn_nclr: bytes,
    o1_rn_ncer: bytes,
    rank_idx: int,
    tpl_ncgr_raw: bytes,
    tpl_nscr_raw: bytes,
    tpl_nclr_raw: bytes,
) -> tuple[bytes, bytes, bytes, dict]:
    """Composite O1 rank_bg1 + rank_name cell rank_idx at (120, 72) into a 256x192 4bpp BG (<=16 banks, <32 KB)."""
    assert 0 <= rank_idx <= 11
    bg_g = _parse_nitro_chunks(decompress_auto(o1_bg1_ncgr))[b"RAHC"]
    bg_p = _parse_nitro_chunks(decompress_auto(o1_bg1_nclr))[b"TTLP"]
    bg_s = _parse_nitro_chunks(decompress_auto(o1_bg1_nscr))[b"NRCS"]
    bg_tiles = bg_g[struct.unpack_from("<I", bg_g, 20)[0] :][: struct.unpack_from("<I", bg_g, 16)[0]]
    bg_poff = struct.unpack_from("<I", bg_p, 12)[0]
    bg_pal = [struct.unpack_from("<H", bg_p, bg_poff + i * 2)[0] for i in range(struct.unpack_from("<I", bg_p, 8)[0] // 2)]
    bg_scr = [struct.unpack_from("<H", bg_s, 12 + i * 2)[0] for i in range(struct.unpack_from("<I", bg_s, 8)[0] // 2)]
    backdrop = bg_pal[0]

    rn_g = _parse_nitro_chunks(decompress_auto(o1_rn_ncgr))[b"RAHC"]
    rn_p = _parse_nitro_chunks(decompress_auto(o1_rn_nclr))[b"TTLP"]
    rn_e = _parse_nitro_chunks(decompress_auto(o1_rn_ncer))[b"KBEC"]
    rn_fmt, rn_map_flag = struct.unpack_from("<II", rn_g, 4)
    assert rn_fmt == 3 and (rn_map_flag & 0x10), (
        f"Unexpected rank_name NCGR fmt={rn_fmt}, map_flag=0x{rn_map_flag:X}"
    )
    bshift = (rn_map_flag >> 20) & 3  # 0x100010 -> 1D 64B boundary (bshift=1, tid*2)
    rn_tiles = rn_g[struct.unpack_from("<I", rn_g, 20)[0] :][: struct.unpack_from("<I", rn_g, 16)[0]]
    rn_poff = struct.unpack_from("<I", rn_p, 12)[0]
    rn_pal = [struct.unpack_from("<H", rn_p, rn_poff + i * 2)[0] for i in range(struct.unpack_from("<I", rn_p, 8)[0] // 2)]
    ncells, ctype, coff = struct.unpack_from("<HHI", rn_e, 0)
    assert rank_idx < ncells

    # 1. Render rank_bg1 (256x192)
    canvas = [[backdrop] * 256 for _ in range(192)]
    for ty in range(24):
        for tx in range(32):
            e = bg_scr[ty * 32 + tx]
            tid, hf, vf, pb = e & 0x3FF, (e >> 10) & 1, (e >> 11) & 1, (e >> 12) & 0xF
            for py in range(8):
                sy = 7 - py if vf else py
                row_y = ty * 8 + py
                for px in range(8):
                    sx = 7 - px if hf else px
                    b = bg_tiles[tid * 32 + sy * 4 + (sx >> 1)]
                    ci = (b >> 4) if (sx & 1) else (b & 0xF)
                    canvas[row_y][tx * 8 + px] = backdrop if ci == 0 else bg_pal[pb * 16 + ci]

    # 2. Overlay rank_name cell rank_idx at (120, 72) in reverse OAM order (OAM 0 on top)
    rec_sz = 16 if ctype == 1 else 8
    noam, _, oam_off = struct.unpack_from("<HHI", rn_e, coff + rank_idx * rec_sz)
    base = coff + ncells * rec_sz + oam_off
    for j in range(noam - 1, -1, -1):
        a0, a1, a2 = struct.unpack_from("<3H", rn_e, base + j * 6)
        oy = a0 & 0xFF
        if oy >= 128:
            oy -= 256
        ox = a1 & 0x1FF
        if ox >= 256:
            ox -= 512
        hf = (a1 >> 12) & 1
        vf = (a1 >> 13) & 1
        w, h = OAM_SHAPE_SIZE[((a0 >> 14) & 3, (a1 >> 14) & 3)]
        tid0 = (a2 & 0x3FF) << bshift
        pb = (a2 >> 12) & 0xF
        tw = w // 8
        for py in range(h):
            sy = (h - 1 - py) if vf else py
            dy = O1_RANK_NAME_Y + oy + py
            if not (0 <= dy < 192):
                continue
            for px in range(w):
                sx = (w - 1 - px) if hf else px
                dx = O1_RANK_NAME_X + ox + px
                if not (0 <= dx < 256):
                    continue
                tid = tid0 + (sy // 8) * tw + (sx // 8)
                b = rn_tiles[tid * 32 + (sy % 8) * 4 + ((sx % 8) >> 1)]
                ci = (b >> 4) if (sx & 1) else (b & 0xF)
                if ci != 0:
                    canvas[dy][dx] = rn_pal[pb * 16 + ci]

    # 3. Extract 32x24 8x8 tiles; quantize any tile with >15 non-backdrop colors down to <=15
    tile_pixels: list[list[int]] = []
    tile_csets: list[frozenset[int]] = []
    for ty in range(24):
        for tx in range(32):
            pxs = [canvas[ty * 8 + py][tx * 8 + px] for py in range(8) for px in range(8)]
            counts: dict[int, int] = {}
            for c in pxs:
                if c != backdrop:
                    counts[c] = counts.get(c, 0) + 1
            if len(counts) > 15:
                remap: dict[int, int] = {}
                while len(counts) > 15:
                    clist = list(counts.keys())
                    best_pair = (clist[0], clist[1])
                    best_d = 10**12
                    for i in range(len(clist)):
                        for k in range(i + 1, len(clist)):
                            d = _bgr555_dist2(clist[i], clist[k])
                            if d < best_d:
                                best_d = d
                                best_pair = (clist[i], clist[k])
                    ca, cb = best_pair
                    keep, drop = (ca, cb) if counts[ca] >= counts[cb] else (cb, ca)
                    counts[keep] += counts.pop(drop)
                    for rk, rv in list(remap.items()):
                        if rv == drop:
                            remap[rk] = keep
                    remap[drop] = keep
                pxs = [remap.get(c, c) for c in pxs]
            tile_pixels.append(pxs)
            tile_csets.append(frozenset(counts.keys()))

    # 4. Greedy palette bank packing (<= 16 banks, each bank has slot 0 = backdrop + <= 15 colors)
    banks: list[set[int]] = []
    for cs in sorted(set(tile_csets), key=len, reverse=True):
        placed = False
        for bset in banks:
            if len(bset | cs) <= 15:
                bset |= cs
                placed = True
                break
        if not placed:
            banks.append(set(cs))
    assert len(banks) <= 16, f"rank_bg_t{rank_idx + 1} requires {len(banks)} > 16 palette banks"

    bank_pal: list[list[int]] = []
    bank_map: list[dict[int, int]] = []
    for bset in banks:
        ordered = [backdrop] + sorted(bset)
        ordered += [0] * (16 - len(ordered))
        bank_pal.append(ordered)
        cmap = {backdrop: 0}
        for ci in range(1, 16):
            if ordered[ci] != 0 or ci <= len(bset):
                cmap.setdefault(ordered[ci], ci)
        bank_map.append(cmap)

    pal_256 = [0] * 256
    for bi, bcols in enumerate(bank_pal):
        pal_256[bi * 16 : bi * 16 + 16] = bcols

    # 5. Encode 4bpp tiles with exact deduplication
    tile_to_id: dict[bytes, int] = {}
    unique_tiles = bytearray()
    scr_entries: list[int] = []
    for pxs, cs in zip(tile_pixels, tile_csets):
        bi = next(i for i, bset in enumerate(banks) if cs <= bset)
        cmap = bank_map[bi]
        tbytes = bytearray(32)
        for i in range(0, 64, 2):
            tbytes[i >> 1] = (cmap[pxs[i]] & 0xF) | ((cmap[pxs[i + 1]] & 0xF) << 4)
        tb = bytes(tbytes)
        tid = tile_to_id.get(tb)
        if tid is None:
            tid = len(tile_to_id)
            tile_to_id[tb] = tid
            unique_tiles.extend(tb)
        scr_entries.append((bi << 12) | tid)

    ncgr_c, nscr_c, nclr_c = _build_4bpp_bg_from_o2_templates(
        bytes(unique_tiles), scr_entries, pal_256, tpl_ncgr_raw, tpl_nscr_raw, tpl_nclr_raw
    )
    stats = {"num_tiles": len(tile_to_id), "tile_dsize": len(unique_tiles), "num_banks": len(banks)}
    return ncgr_c, nscr_c, nclr_c, stats


def convert_o1_rank_bg_bottom(
    o1_ncgr_raw: bytes,
    o1_nscr_raw: bytes,
    o1_nclr_raw: bytes,
    tpl_ncgr_raw: bytes,
    tpl_nscr_raw: bytes,
    tpl_nclr_raw: bytes,
) -> tuple[bytes, bytes, bytes]:
    """Repack O1 4bpp rank_bg2 / rank_bg2_max onto O2 rank_bg_b1/b2 templates (supports 256x192 and 256x256)."""
    g = decompress_auto(o1_ncgr_raw)
    s = decompress_auto(o1_nscr_raw)
    c = decompress_auto(o1_nclr_raw)
    bg_g = _parse_nitro_chunks(g)[b"RAHC"]
    bg_s = _parse_nitro_chunks(s)[b"NRCS"]
    bg_p = _parse_nitro_chunks(c)[b"TTLP"]

    fmt = struct.unpack_from("<I", bg_g, 4)[0]
    tile_dsize = struct.unpack_from("<I", bg_g, 16)[0]
    doff = struct.unpack_from("<I", bg_g, 20)[0]
    assert fmt == 3 and tile_dsize % 32 == 0 and tile_dsize < 32768
    tile_data = bg_g[doff : doff + tile_dsize]

    scr_entries = list(struct.unpack_from("<768H", bg_s, 12))
    poff = struct.unpack_from("<I", bg_p, 12)[0]
    pal_256 = list(struct.unpack_from("<256H", bg_p, poff))

    return _build_4bpp_bg_from_o2_templates(
        tile_data, scr_entries, pal_256, tpl_ncgr_raw, tpl_nscr_raw, tpl_nclr_raw
    )


def patch_o1_rank_screen(r1_files: dict[str, bytes], r2_files: dict[str, bytes]) -> dict:
    """Track E: port O1 top_rank, rank_bg_t1..t13, rank_bg_b1..b2, and rank_plate01..02 (JP/KR auto)."""
    # 1. Main menu rank plate (top_rank)
    tr_ntft, tr_ntfp = build_o1_top_rank_texture(
        r1_files["data/3d/menu/rank_level.ntft_"],
        r1_files["data/3d/menu/rank_level.ntfp_"],
    )
    r2_files["data/3d/menu/top_rank.ntft_"] = tr_ntft
    r2_files["data/3d/menu/top_rank.ntfp_"] = tr_ntfp

    # 2. Rank screen bottom large plates (rank_plate01..02)
    p1_ntft, p1_ntfp, p2_ntft, p2_ntfp = build_o1_rank_plates(
        r1_files["data/3d/menu/rank_level.ntft_"],
        r1_files["data/3d/menu/rank_level.ntfp_"],
    )
    r2_files["data/3d/menu/rank_plate01.ntft_"] = p1_ntft
    r2_files["data/3d/menu/rank_plate01.ntfp_"] = p1_ntfp
    r2_files["data/3d/menu/rank_plate02.ntft_"] = p2_ntft
    r2_files["data/3d/menu/rank_plate02.ntfp_"] = p2_ntfp

    # 3. Rank screen top 13 BGs (rank_bg_t1..t12 <- rank 0..11; t13 <- rank 11 duplicate)
    top_stats: dict[str, dict] = {}
    for idx in range(13):
        o1_rank = min(idx, 11)
        dst = f"data/2d/menu/rank_bg_t{idx + 1}"
        ncgr_c, nscr_c, nclr_c, st = build_o1_rank_bg_top(
            r1_files["data/2d/bg/rank_bg1.NCGR_"],
            r1_files["data/2d/bg/rank_bg1.NCLR_"],
            r1_files["data/2d/bg/rank_bg1.NSCR_"],
            r1_files["data/2d/menu/rank_name.NCGR_"],
            r1_files["data/2d/menu/rank_name.NCLR_"],
            r1_files["data/2d/menu/rank_name.NCER_"],
            o1_rank,
            r2_files[dst + ".NCGR_"],
            r2_files[dst + ".NSCR_"],
            r2_files[dst + ".NCLR_"],
        )
        r2_files[dst + ".NCGR_"] = ncgr_c
        r2_files[dst + ".NSCR_"] = nscr_c
        r2_files[dst + ".NCLR_"] = nclr_c
        top_stats[f"t{idx + 1}"] = st

    # 4. Rank screen bottom BGs (rank_bg_b1 <- rank_bg2, rank_bg_b2 <- rank_bg2 + rank_bg2_max)
    for dst, nscr_key in (
        ("data/2d/menu/rank_bg_b1", "data/2d/bg/rank_bg2.NSCR_"),
        ("data/2d/menu/rank_bg_b2", "data/2d/bg/rank_bg2_max.NSCR_"),
    ):
        ncgr_c, nscr_c, nclr_c = convert_o1_rank_bg_bottom(
            r1_files["data/2d/bg/rank_bg2.NCGR_"],
            r1_files[nscr_key],
            r1_files["data/2d/bg/rank_bg2.NCLR_"],
            r2_files[dst + ".NCGR_"],
            r2_files[dst + ".NSCR_"],
            r2_files[dst + ".NCLR_"],
        )
        r2_files[dst + ".NCGR_"] = ncgr_c
        r2_files[dst + ".NSCR_"] = nscr_c
        r2_files[dst + ".NCLR_"] = nclr_c

    return top_stats
