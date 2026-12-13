"""Parser and v9 -> v13 converter for Ouendan .seq_ beatmap files."""

from dataclasses import dataclass
import struct


@dataclass
class ParsedSeq:
    version: int
    header_ints: tuple[int, ...]  # 31 int32s (0x00..0x7B)
    v13_unk_pair1: tuple[int, int]  # 2 int32s at 0x7C..0x83 (v13 only)
    circle_approach: bytes  # 4 bytes (v9: 0x7C..0x7F, v13: 0x84..0x87)
    v13_unk_pair2: tuple[int, int]  # 2 int32s at 0x88..0x8F (v13 only)
    speed_param: int  # uint16 (v9: 0x80..0x81, v13: 0x90..0x91)
    unk_b: int  # uint8 (v9: 0x82, v13: 0x92)
    hit_seqarc: int  # uint16 (v9: 0x83..0x84, v13: 0x93..0x94)
    hit_bank: int  # uint16 (v9: 0x85..0x86, v13: 0x95..0x96)
    palette: bytes  # 32 bytes (16 uint16)
    b0: int
    song_len: int
    b1: int
    strms: list[tuple[int, int]]  # (time, strm_id)
    objects_raw: bytes  # exact serialized object stream
    n_obj: int
    pad0: int
    exts: list[tuple[int, int, int]]  # (u32, u8, u32)
    sec1_raw: bytes  # n_sec1 * 8
    n_sec1: int
    pad1: int
    sec2_raw: bytes  # n_sec2 * 12
    n_sec2: int
    pad2: int
    sec3_raw: bytes  # n_sec3 * 8
    n_sec3: int
    pad3: int
    sec4: list[tuple[int, int, int, int, int]]  # (time, b4, anim_id, dur, flags)
    tail: bytes  # 26 bytes


def parse_seq(data: bytes) -> ParsedSeq:
    """Parse a decompressed v9 (Ouendan 1) or v13 (Ouendan 2) .seq file."""
    ver = struct.unpack_from("<i", data, 0)[0]
    if ver not in (9, 13):
        raise ValueError(f"Unsupported SEQ version: {ver}")

    header_ints = struct.unpack_from("<31i", data, 0)
    if ver == 9:
        v13_unk_pair1 = (3, 5)
        circle_approach = data[0x7C:0x80]
        v13_unk_pair2 = (48, 0)
        speed_param = struct.unpack_from("<H", data, 0x80)[0]
        unk_b = data[0x82]
        hit_seqarc, hit_bank = struct.unpack_from("<HH", data, 0x83)
        p = 0x87
    else:
        v13_unk_pair1 = struct.unpack_from("<2i", data, 0x7C)
        circle_approach = data[0x84:0x88]
        v13_unk_pair2 = struct.unpack_from("<2i", data, 0x88)
        speed_param = struct.unpack_from("<H", data, 0x90)[0]
        unk_b = data[0x92]
        hit_seqarc, hit_bank = struct.unpack_from("<HH", data, 0x93)
        p = 0x97

    palette = data[p : p + 32]
    p += 32
    b0 = data[p]
    p += 1
    song_len = struct.unpack_from("<I", data, p)[0]
    p += 4
    b1 = data[p]
    p += 1
    n_strm = struct.unpack_from("<I", data, p)[0]
    p += 4
    strms = [struct.unpack_from("<II", data, p + i * 8) for i in range(n_strm)]
    p += n_strm * 8

    n_obj = struct.unpack_from("<H", data, p)[0]
    p += 2
    obj_start = p
    for _ in range(n_obj):
        ot = data[p]
        p += 1
        if ot == 0:
            p += 12
        elif ot == 1:
            p += 20
            _, npts2 = struct.unpack_from("<HH", data, p)
            p += 4 + npts2 * 4
        elif ot == 2:
            p += 14
        else:
            raise ValueError(f"Unknown hit object type {ot} at 0x{p - 1:X}")
    objects_raw = data[obj_start:p]

    pad0 = data[p]
    p += 1
    exts: list[tuple[int, int, int]] = []
    if ver == 13:
        n_ext = struct.unpack_from("<I", data, p)[0]
        p += 4
        for _ in range(n_ext):
            exts.append(struct.unpack_from("<IBI", data, p))
            p += 9

    n_sec1 = struct.unpack_from("<I", data, p)[0]
    p += 4
    sec1_raw = data[p : p + n_sec1 * 8]
    p += n_sec1 * 8
    pad1 = data[p]
    p += 1

    n_sec2 = struct.unpack_from("<I", data, p)[0]
    p += 4
    sec2_raw = data[p : p + n_sec2 * 12]
    p += n_sec2 * 12
    pad2 = data[p]
    p += 1

    n_sec3 = struct.unpack_from("<I", data, p)[0]
    p += 4
    sec3_raw = data[p : p + n_sec3 * 8]
    p += n_sec3 * 8
    pad3 = data[p]
    p += 1

    n_sec4 = struct.unpack_from("<I", data, p)[0]
    p += 4
    sec4 = [struct.unpack_from("<IBBBB", data, p + i * 8) for i in range(n_sec4)]
    p += n_sec4 * 8

    tail = data[p:]
    if len(tail) != 26:
        raise ValueError(f"Unexpected SEQ tail length {len(tail)} (expected 26)")

    return ParsedSeq(
        version=ver,
        header_ints=header_ints,
        v13_unk_pair1=v13_unk_pair1,
        circle_approach=circle_approach,
        v13_unk_pair2=v13_unk_pair2,
        speed_param=speed_param,
        unk_b=unk_b,
        hit_seqarc=hit_seqarc,
        hit_bank=hit_bank,
        palette=palette,
        b0=b0,
        song_len=song_len,
        b1=b1,
        strms=strms,
        objects_raw=objects_raw,
        n_obj=n_obj,
        pad0=pad0,
        exts=exts,
        sec1_raw=sec1_raw,
        n_sec1=n_sec1,
        pad1=pad1,
        sec2_raw=sec2_raw,
        n_sec2=n_sec2,
        pad2=pad2,
        sec3_raw=sec3_raw,
        n_sec3=n_sec3,
        pad3=pad3,
        sec4=sec4,
        tail=tail,
    )


def map_o1_anim_to_o2(anim_id: int) -> int:
    """Map Ouendan 1 AS_GAME_Anim index (0..48) to Ouendan 2 CHRGCHR index."""
    if 0 <= anim_id < 45:
        return (anim_id // 5) * 10 + (anim_id % 5)
    if anim_id in (45, 46):
        return 0  # OU_GAME_000
    if anim_id in (47, 48):
        return 97  # OU_GAME_IDLE_A
    return 97


def convert_seq_v9_to_v13(
    o1_data: bytes,
    o2_template_data: bytes,
    target_oml_name: str,
    strms_override: list[tuple[int, int]] | None = None,
    sec1_override: list[tuple[int, int]] | None = None,
    intro_skip_target: int | None = None,
) -> bytes:
    """Convert a decompressed Ouendan 1 v9 .seq to an Ouendan 2 v13 .seq."""
    src = parse_seq(o1_data)
    tpl = parse_seq(o2_template_data)

    if src.version != 9:
        raise ValueError(f"Expected source v9, got {src.version}")
    if tpl.version != 13:
        raise ValueError(f"Expected template v13, got {tpl.version}")

    out = bytearray()

    # 31 header int32s: ver=13, keep O1 gameplay/HP/score fields (1..30)
    hdr_ints = list(src.header_ints)
    hdr_ints[0] = 13
    out.extend(struct.pack("<31i", *hdr_ints))

    # v13-specific fields + copied v9 approach/speed params + O1 hit-sound IDs (0..3)
    # Unify v13_unk_pair2 to (48, 0) across all difficulties (e/n/h/x) to match O1 Easy approach ring size
    out.extend(struct.pack("<2i", *tpl.v13_unk_pair1))
    out.extend(src.circle_approach)
    out.extend(struct.pack("<2i", 48, 0))
    out.extend(struct.pack("<HB", src.speed_param, src.unk_b))
    out.extend(struct.pack("<HH", src.hit_seqarc, src.hit_bank))

    out.extend(src.palette)
    out.append(src.b0)
    out.extend(struct.pack("<I", src.song_len))
    out.append(src.b1)

    strms_list = src.strms if strms_override is None else strms_override
    out.extend(struct.pack("<I", len(strms_list)))
    for t_val, strm_id in strms_list:
        out.extend(struct.pack("<II", t_val, strm_id))

    out.extend(struct.pack("<H", src.n_obj))
    out.extend(src.objects_raw)

    out.append(src.pad0)
    # v13 extension block: 1 entry (0, 0, speed_param_or_tpl)
    # In O2, exts[0][2] matches the 2-byte/3-byte value around 0x90..0x92 (0x860 / 0x830 / 0xcd0)
    out.extend(struct.pack("<I", 1))
    out.extend(struct.pack("<IBI", 0, 0, src.speed_param))

    if sec1_override is not None:
        out.extend(struct.pack("<I", len(sec1_override)))
        for t_val, typ in sec1_override:
            out.extend(struct.pack("<II", t_val, typ))
    elif intro_skip_target is not None:
        events = [list(struct.unpack_from("<II", src.sec1_raw, i * 8)) for i in range(src.n_sec1)]
        assert len(events) >= 3 and events[0][1] == 3 and events[1][1] == 4 and events[2][1] == 0
        t3 = events[0][0]
        t4_old = events[1][0]
        t0_new = intro_skip_target
        t4_new = max(t3 + 1, min(t4_old, t0_new - 1))
        assert t3 < t4_new < t0_new
        if len(events) > 3:
            assert t0_new < events[3][0]
        events[1][0] = t4_new
        events[2][0] = t0_new
        out.extend(struct.pack("<I", len(events)))
        for t_val, typ in events:
            out.extend(struct.pack("<II", t_val, typ))
    else:
        out.extend(struct.pack("<I", src.n_sec1))
        out.extend(src.sec1_raw)
    out.append(src.pad1)

    out.extend(struct.pack("<I", src.n_sec2))
    out.extend(src.sec2_raw)
    out.append(src.pad2)

    out.extend(struct.pack("<I", src.n_sec3))
    out.extend(src.sec3_raw)
    out.append(src.pad3)

    out.extend(struct.pack("<I", len(src.sec4)))
    for t_val, b4, anim_id, dur, flags in src.sec4:
        mapped_anim = map_o1_anim_to_o2(anim_id)
        out.extend(struct.pack("<IBBBB", t_val, b4, mapped_anim, dur, flags))

    # 26-byte v13 tail: uint16(1) + 19-byte null-padded oml filename + 5-byte sentinel
    oml_bytes = target_oml_name.encode("ascii")
    if len(oml_bytes) > 18:
        raise ValueError(f"OML name too long: {target_oml_name}")
    out.extend(struct.pack("<H", 1))
    out.extend(oml_bytes.ljust(19, b"\x00"))
    out.extend(b"\x7c\xf0\x06\x95\x7c")

    return bytes(out)


def iter_seq_objects(objects_raw: bytes, n_obj: int) -> list[tuple[int, int, int, bytes]]:
    """Decode hit objects from objects_raw into (obj_type, start_time, end_time, raw_bytes)."""
    out: list[tuple[int, int, int, bytes]] = []
    p = 0
    for _ in range(n_obj):
        ot = objects_raw[p]
        start_p = p
        p += 1
        if ot == 0:
            t_start = struct.unpack_from("<I", objects_raw, p + 2)[0]
            t_end = t_start
            p += 12
        elif ot == 1:
            t_start = struct.unpack_from("<I", objects_raw, p + 2)[0]
            passes = max(1, objects_raw[p + 9])
            p += 20
            _, npts2 = struct.unpack_from("<HH", objects_raw, p)
            p += 4 + npts2 * 4
            t_end = t_start + npts2 * passes
        elif ot == 2:
            t_start = struct.unpack_from("<I", objects_raw, p + 2)[0]
            dur = struct.unpack_from("<H", objects_raw, p + 10)[0]
            t_end = t_start + dur
            p += 14
        else:
            raise ValueError(f"Unknown hit object type {ot} at 0x{start_p:X}")
        out.append((ot, t_start, t_end, objects_raw[start_p:p]))
    if p != len(objects_raw):
        raise ValueError(f"objects_raw trailing bytes: parsed {p} of {len(objects_raw)}")
    return out


def extract_demo_seq_v13(v13_data: bytes, tail_margin: int = 270) -> bytes:
    """Extract section 1 (sec1[:4], song_len = sec1[3].time + tail_margin) from a v13 .seq for demo playback."""
    src = parse_seq(v13_data)
    if src.version != 13:
        raise ValueError(f"Expected v13 .seq, got v{src.version}")

    sec1_events = [struct.unpack_from("<II", src.sec1_raw, i * 8) for i in range(src.n_sec1)]
    if len(sec1_events) < 4 or sec1_events[3][1] != 1:
        raise ValueError(f"Expected sec1[:4] ending with type=1, got {sec1_events[:4]}")

    demo_sec1 = sec1_events[:4]
    demo_song_len = demo_sec1[3][0] + tail_margin

    demo_strms = [(t, sid) for t, sid in src.strms if t <= demo_song_len]
    objs = iter_seq_objects(src.objects_raw, src.n_obj)
    demo_objs = [raw for _ot, t0, t1, raw in objs if t0 <= demo_song_len and t1 <= demo_song_len]

    sec2_events = [struct.unpack_from("<III", src.sec2_raw, i * 12) for i in range(src.n_sec2)]
    demo_sec2 = [ev for ev in sec2_events if ev[0] <= demo_song_len]

    sec3_events = [struct.unpack_from("<II", src.sec3_raw, i * 8) for i in range(src.n_sec3)]
    demo_sec3 = [ev for ev in sec3_events if ev[0] <= demo_song_len]

    demo_sec4 = [ev for ev in src.sec4 if ev[0] <= demo_song_len]

    out = bytearray()
    out.extend(struct.pack("<31i", *src.header_ints))
    out.extend(struct.pack("<2i", *src.v13_unk_pair1))
    out.extend(src.circle_approach)
    out.extend(struct.pack("<2i", *src.v13_unk_pair2))
    out.extend(struct.pack("<HB", src.speed_param, src.unk_b))
    out.extend(struct.pack("<HH", src.hit_seqarc, src.hit_bank))
    out.extend(src.palette)
    out.append(src.b0)
    out.extend(struct.pack("<I", demo_song_len))
    out.append(src.b1)

    out.extend(struct.pack("<I", len(demo_strms)))
    for t_val, strm_id in demo_strms:
        out.extend(struct.pack("<II", t_val, strm_id))

    out.extend(struct.pack("<H", len(demo_objs)))
    for raw in demo_objs:
        out.extend(raw)

    out.append(src.pad0)
    out.extend(struct.pack("<I", len(src.exts)))
    for ext in src.exts:
        out.extend(struct.pack("<IBI", *ext))

    out.extend(struct.pack("<I", len(demo_sec1)))
    for t_val, typ in demo_sec1:
        out.extend(struct.pack("<II", t_val, typ))
    out.append(src.pad1)

    out.extend(struct.pack("<I", len(demo_sec2)))
    for ev in demo_sec2:
        out.extend(struct.pack("<III", *ev))
    out.append(src.pad2)

    out.extend(struct.pack("<I", len(demo_sec3)))
    for ev in demo_sec3:
        out.extend(struct.pack("<II", *ev))
    out.append(src.pad3)

    out.extend(struct.pack("<I", len(demo_sec4)))
    for ev in demo_sec4:
        out.extend(struct.pack("<IBBBB", *ev))

    out.extend(src.tail)
    return bytes(out)
