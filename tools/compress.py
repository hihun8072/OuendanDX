"""Compression utilities for Nintendo DS Nitro LZ77 (0x10) and Ouendan 2 LZO1X (1OZL)."""

from collections import defaultdict
import struct


def lz77_decompress(data: bytes) -> bytes:
    """Decompress Nintendo Nitro LZ77 (type 0x10) data."""
    if not data or data[0] != 0x10:
        raise ValueError("Not Nitro LZ77 (0x10) data")
    out_len = data[1] | (data[2] << 8) | (data[3] << 16)
    out = bytearray()
    pos = 4
    n = len(data)
    while len(out) < out_len and pos < n:
        flags = data[pos]
        pos += 1
        for i in range(8):
            if len(out) >= out_len or pos >= n:
                break
            if flags & (0x80 >> i):
                b1 = data[pos]
                b2 = data[pos + 1]
                pos += 2
                length = ((b1 >> 4) & 0xF) + 3
                disp = (((b1 & 0xF) << 8) | b2) + 1
                for _ in range(length):
                    out.append(out[-disp])
            else:
                out.append(data[pos])
                pos += 1
    if len(out) != out_len:
        raise ValueError(f"LZ77 length mismatch: got {len(out)}, expected {out_len}")
    return bytes(out)


def lz77_compress(data: bytes) -> bytes:
    """Compress bytes into Nintendo Nitro LZ77 (type 0x10) format.

    Uses dist >= 2 so the output is safe for both WRAM (MI_UncompressLZ8)
    and 16-bit VRAM decompression.
    """
    n = len(data)
    if n > 0xFFFFFF:
        raise ValueError(f"Data too large for Nitro LZ77 24-bit header: {n} bytes")
    out = bytearray(4)
    out[0] = 0x10
    out[1] = n & 0xFF
    out[2] = (n >> 8) & 0xFF
    out[3] = (n >> 16) & 0xFF

    if n == 0:
        return bytes(out)

    # Hash chain of 3-byte prefixes: head[trig] -> list of recent positions
    positions: dict[bytes, list[int]] = defaultdict(list)
    pos = 0

    while pos < n:
        flag_pos = len(out)
        out.append(0)
        flags = 0

        for bit in range(8):
            if pos >= n:
                break

            best_len = 0
            best_dist = 0

            if pos + 3 <= n:
                trig = data[pos : pos + 3]
                cands = positions.get(trig)
                if cands:
                    min_pos = max(0, pos - 4096)
                    # Iterate backwards over recent candidates (capped for speed)
                    checked = 0
                    for cand in reversed(cands):
                        if cand < min_pos:
                            break
                        dist = pos - cand
                        if dist < 2:
                            continue
                        max_m = min(18, n - pos)
                        mlen = 3
                        while mlen < max_m and data[cand + mlen] == data[pos + mlen]:
                            mlen += 1
                        if mlen > best_len:
                            best_len = mlen
                            best_dist = dist
                            if best_len == 18:
                                break
                        checked += 1
                        if checked >= 32:
                            break

            if best_len >= 3:
                flags |= 0x80 >> bit
                disp_enc = best_dist - 1
                len_enc = best_len - 3
                out.append((len_enc << 4) | ((disp_enc >> 8) & 0xF))
                out.append(disp_enc & 0xFF)
                end_pos = pos + best_len
                while pos < end_pos:
                    if pos + 3 <= n:
                        lst = positions[data[pos : pos + 3]]
                        lst.append(pos)
                        if len(lst) > 64:
                            del lst[:-32]
                    pos += 1
            else:
                out.append(data[pos])
                if pos + 3 <= n:
                    lst = positions[data[pos : pos + 3]]
                    lst.append(pos)
                    if len(lst) > 64:
                        del lst[:-32]
                pos += 1

        out[flag_pos] = flags

    # Pad to 4-byte alignment? Nitro LZ77 doesn't require trailing padding,
    # ROM FAT handles file size, but keep exact byte length.
    return bytes(out)


def lzo1x_decompress(src: bytes) -> bytes:
    """Decompress Ouendan 2 '1OZL' wrapped LZO1X data."""
    if src[:4] != b"1OZL":
        raise ValueError("Not 1OZL LZO1X data")
    out_len, comp_len = struct.unpack_from("<2I", src, 4)
    buf = src[12 : 12 + comp_len]
    out = bytearray()
    ip = 0
    t = buf[ip]
    ip += 1
    if t > 17:
        t -= 17
        out.extend(buf[ip : ip + t])
        ip += t
        if t < 4:
            t = buf[ip]
            ip += 1
            goto = "match"
        else:
            goto = "first_literal_run"
    else:
        ip -= 1
        goto = "outer"

    while True:
        if goto == "outer":
            t = buf[ip]
            ip += 1
            if t >= 16:
                goto = "match"
            else:
                if t == 0:
                    while buf[ip] == 0:
                        t += 255
                        ip += 1
                    t += 15 + buf[ip]
                    ip += 1
                out.extend(buf[ip : ip + t + 3])
                ip += t + 3
                goto = "first_literal_run"

        if goto == "first_literal_run":
            t = buf[ip]
            ip += 1
            if t >= 16:
                goto = "match"
            else:
                m_pos = len(out) - (1 + 0x0800) - (t >> 2) - (buf[ip] << 2)
                ip += 1
                for _ in range(3):
                    out.append(out[m_pos])
                    m_pos += 1
                goto = "match_done"

        if goto == "match":
            if t >= 64:
                m_pos = len(out) - 1 - ((t >> 2) & 7) - (buf[ip] << 3)
                ip += 1
                m_len = (t >> 5) - 1 + 2
            elif t >= 32:
                m_len = t & 31
                if m_len == 0:
                    while buf[ip] == 0:
                        m_len += 255
                        ip += 1
                    m_len += 31 + buf[ip]
                    ip += 1
                b0, b1 = buf[ip], buf[ip + 1]
                ip += 2
                m_pos = len(out) - 1 - (b0 >> 2) - (b1 << 6)
                m_len += 2
            elif t >= 16:
                m_pos = len(out) - ((t & 8) << 11)
                m_len = t & 7
                if m_len == 0:
                    while buf[ip] == 0:
                        m_len += 255
                        ip += 1
                    m_len += 7 + buf[ip]
                    ip += 1
                b0, b1 = buf[ip], buf[ip + 1]
                ip += 2
                m_pos -= (b0 >> 2) + (b1 << 6)
                if m_pos == len(out):
                    break
                m_pos -= 0x4000
                m_len += 2
            else:
                m_pos = len(out) - 1 - (t >> 2) - (buf[ip] << 2)
                ip += 1
                m_len = 2

            for _ in range(m_len):
                out.append(out[m_pos])
                m_pos += 1
            goto = "match_done"

        if goto == "match_done":
            lit = buf[ip - 2] & 3
            if lit == 0:
                goto = "outer"
            else:
                out.extend(buf[ip : ip + lit])
                ip += lit
                t = buf[ip]
                ip += 1
                goto = "match"

    if len(out) != out_len:
        raise ValueError(f"LZO1X length mismatch: got {len(out)}, expected {out_len}")
    return bytes(out)


def decompress_auto(data: bytes) -> bytes:
    """Decompress 1OZL or Nitro LZ77 (0x10) data, or return raw bytes if uncompressed."""
    if data[:4] == b"1OZL":
        return lzo1x_decompress(data)
    if data and data[0] == 0x10:
        return lz77_decompress(data)
    return data


def blz_decompress(data: bytes) -> bytes:
    """Decompress Nintendo DS backward-LZ (BLZ) ARM9 or overlay binary."""
    if len(data) < 8:
        return data
    top, extra = struct.unpack_from("<II", data, len(data) - 8)
    hdr_len = (top >> 24) & 0xFF
    comp_size = top & 0xFFFFFF
    if hdr_len < 8 or comp_size == 0 or comp_size > len(data):
        return data
    out = bytearray(data[: len(data) - comp_size] + bytes(comp_size + extra))
    in_pos = len(data) - hdr_len
    out_pos = len(out)
    end_in = len(data) - comp_size
    while in_pos > end_in:
        in_pos -= 1
        flags = data[in_pos]
        for _ in range(8):
            if in_pos <= end_in:
                break
            if flags & 0x80:
                in_pos -= 2
                pair = (data[in_pos + 1] << 8) | data[in_pos]
                length = ((pair >> 12) & 0xF) + 3
                disp = (pair & 0xFFF) + 3
                for _ in range(length):
                    out_pos -= 1
                    out[out_pos] = out[out_pos + disp]
            else:
                in_pos -= 1
                out_pos -= 1
                out[out_pos] = data[in_pos]
            flags <<= 1
    return bytes(out)
