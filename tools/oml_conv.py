"""Parser and converter for Ouendan .oml_ cutscene timeline and .omv_ helper utilities."""

from dataclasses import dataclass
import re
import struct

from compress import decompress_auto


@dataclass
class ParsedOml:
    version: int
    header_ints: tuple[int, ...]
    movies: list[str]
    events: list[tuple[int, int, int, int, int, int, int]]  # (frame, m0, m1, m2, m3, m4, m5)


def parse_oml(data: bytes) -> ParsedOml:
    """Parse a decompressed v1, v2, or v3 .oml file."""
    ver = struct.unpack_from("<i", data, 0)[0]
    if ver == 1:
        nh = 2
    elif ver in (2, 3):
        nh = 8
    else:
        raise ValueError(f"Unsupported OML version: {ver}")

    hdr_ints = struct.unpack_from(f"<{nh}i", data, 4)
    off = 4 + nh * 4
    cnt = struct.unpack_from("<i", data, off)[0]
    off += 4

    movies: list[str] = []
    for _ in range(cnt):
        raw_name = data[off : off + 32]
        movies.append(raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace"))
        off += 32

    ne = struct.unpack_from("<i", data, off)[0]
    off += 4
    expected_end = off + ne * 16
    if expected_end != len(data):
        raise ValueError(f"OML length mismatch: expected {expected_end}, got {len(data)}")

    events = [struct.unpack_from("<I6H", data, off + i * 16) for i in range(ne)]
    return ParsedOml(version=ver, header_ints=hdr_ints, movies=movies, events=events)


def serialize_oml(oml: ParsedOml) -> bytes:
    """Serialize ParsedOml back to binary."""
    out = bytearray()
    out.extend(struct.pack("<i", oml.version))
    out.extend(struct.pack(f"<{len(oml.header_ints)}i", *oml.header_ints))
    out.extend(struct.pack("<i", len(oml.movies)))
    for mv in oml.movies:
        b = mv.encode("ascii")
        if len(b) >= 32:
            raise ValueError(f"OML movie path too long (>=32B): {mv}")
        out.extend(b.ljust(32, b"\x00"))
    out.extend(struct.pack("<i", len(oml.events)))
    for ev in oml.events:
        out.extend(struct.pack("<I6H", *ev))
    return bytes(out)


def convert_stage_oml_v1_to_v3(o1_data: bytes) -> bytes:
    """Convert stage gameplay data/seq/sXX.oml (v1) to Ouendan 2 v3 format."""
    src = parse_oml(o1_data)
    if src.version != 1:
        raise ValueError(f"Expected v1 stage OML, got {src.version}")
    seqarc_id, bank_id = src.header_ints
    # O2 v3 header: 4 difficulties SEQARC (e, n, h, x) + 4 difficulties BANK (e, n, h, x)
    new_hdr = (seqarc_id, seqarc_id, seqarc_id, seqarc_id, bank_id, bank_id, bank_id, bank_id)

    # In O1 stage OMLs, m5 is sentinel 66 (0x42). In O2 v3, m5 mirrors m4 (or 0xFFFF).
    new_events = []
    for fr, m0, m1, m2, m3, m4, m5 in src.events:
        new_m5 = 0xFFFF if m0 == 0xFFFF else m4
        new_events.append((fr, m0, m1, m2, m3, m4, new_m5))

    return serialize_oml(ParsedOml(version=3, header_ints=new_hdr, movies=src.movies, events=new_events))


def convert_aux_oml(
    o1_data: bytes,
    target_version: int,
    seqarc_override: int | None = None,
    bank_override: int | None = None,
) -> bytes:
    """Convert O1 intro/govr/clr OML (v1) to target version (v1 or v2), optionally remapping SDAT IDs."""
    src = parse_oml(o1_data)
    sa = src.header_ints[0] if seqarc_override is None else seqarc_override
    bk = src.header_ints[1] if bank_override is None else bank_override

    if target_version == 1:
        new_hdr: tuple[int, ...] = (sa, bk)
    elif target_version == 2:
        new_hdr = (sa, sa, sa, sa, bk, bk, bk, bk)
    else:
        raise ValueError(f"Unsupported aux target_version: {target_version}")

    return serialize_oml(
        ParsedOml(version=target_version, header_ints=new_hdr, movies=src.movies, events=src.events)
    )


_OMV_BG_PATH_RE = re.compile(rb"mv/[a-zA-Z0-9_/-]+/bg[0-9]+_[ms][a-z]?\x00")


def find_omv_bg_string_tracks(dec: bytes) -> list[tuple[int, int, list[tuple[int, str]]]]:
    """Locate BG asset string tracks (u8 type=0, u32 cnt, cnt*(u32 frame, char[24])) in an OMV."""
    tracks: list[tuple[int, int, list[tuple[int, str]]]] = []
    pos = 0
    while True:
        m = _OMV_BG_PATH_RE.search(dec, pos)
        if m is None:
            break
        off = m.start()
        if off >= 9:
            t_type = dec[off - 9]
            cnt, fr0 = struct.unpack_from("<II", dec, off - 8)
            if t_type == 0 and 1 <= cnt <= 128 and fr0 == 0:
                end_off = off - 4 + cnt * 28
                if end_off <= len(dec):
                    entries: list[tuple[int, str]] = []
                    ok = True
                    for i in range(cnt):
                        eoff = off - 4 + i * 28
                        fr = struct.unpack_from("<I", dec, eoff)[0]
                        raw_s = dec[eoff + 4 : eoff + 28].split(b"\x00", 1)[0]
                        if not raw_s.startswith(b"mv/"):
                            ok = False
                            break
                        entries.append((fr, raw_s.decode("ascii")))
                    if ok:
                        tracks.append((off - 9, end_off, entries))
                        pos = end_off
                        continue
        pos = off + 1
    return tracks


def _encode_omv_string_track(entries: list[tuple[int, str]]) -> bytes:
    out = bytearray()
    out.append(0)
    out.extend(struct.pack("<I", len(entries)))
    for fr, path in entries:
        b = path.encode("ascii")
        if len(b) >= 24:
            raise ValueError(f"OMV asset path too long (>=24B): {path}")
        out.extend(struct.pack("<I", fr))
        out.extend(b.ljust(24, b"\x00"))
    return bytes(out)


def _plc01_staggered_schedules(variant: str) -> tuple[int, dict[str, list[tuple[int, str]]]]:
    """Return (expected_frames, {layer_key: [(frame, mv_path), ...]}) for s03/PLC_01_{GK,KT,NL}."""
    if variant == "GK":
        return 24, {
            "bg4_s": [
                (0, "mv/s03/PLC_01_KT/bg4_sa"),
                (6, "mv/s03/PLC_01_KT/bg4_sb"),
                (12, "mv/s03/PLC_01_KT/bg4_sc"),
                (18, "mv/s03/PLC_01_KT/bg4_sb"),
                (24, "mv/s03/PLC_01_KT/bg4_sb"),
            ],
            "bg3_s": [
                (0, "mv/s03/PLC_01_GK/bg3_sa"),
                (2, "mv/s03/PLC_01_GK/bg3_sb"),
                (8, "mv/s03/PLC_01_GK/bg3_sc"),
                (14, "mv/s03/PLC_01_GK/bg3_sb"),
                (20, "mv/s03/PLC_01_GK/bg3_sa"),
                (24, "mv/s03/PLC_01_GK/bg3_sa"),
            ],
            "bg2_s": [
                (0, "mv/s03/PLC_01_KT/bg2_sa"),
                (4, "mv/s03/PLC_01_KT/bg2_sb"),
                (10, "mv/s03/PLC_01_KT/bg2_sa"),
                (16, "mv/s03/PLC_01_KT/bg2_sb"),
                (22, "mv/s03/PLC_01_KT/bg2_sa"),
                (24, "mv/s03/PLC_01_KT/bg2_sa"),
            ],
        }
    if variant == "KT":
        abc, bcba, ba = "abc", "bcba", "ba"
        return 48, {
            "bg4_s": [(f, f"mv/s03/PLC_01_KT/bg4_s{abc[(f // 6) % 3]}") for f in range(0, 48, 6)]
            + [(48, "mv/s03/PLC_01_KT/bg4_sb")],
            "bg3_s": [(0, "mv/s03/PLC_01_KT/bg3_sa")]
            + [(2 + 6 * i, f"mv/s03/PLC_01_KT/bg3_s{bcba[i % 4]}") for i in range(8)]
            + [(48, "mv/s03/PLC_01_KT/bg3_sa")],
            "bg2_s": [(0, "mv/s03/PLC_01_KT/bg2_sa")]
            + [(4 + 6 * i, f"mv/s03/PLC_01_KT/bg2_s{ba[i % 2]}") for i in range(8)]
            + [(48, "mv/s03/PLC_01_KT/bg2_sa")],
        }
    if variant == "NL":
        acb, bcba, ba = "acb", "bcba", "ba"
        return 90, {
            "bg4_s": [(f, f"mv/s03/PLC_01_KT/bg4_s{acb[(f // 6) % 3]}") for f in range(0, 90, 6)]
            + [(90, "mv/s03/PLC_01_KT/bg4_sb")],
            "bg3_s": [(0, "mv/s03/PLC_01_NL/bg3_sa")]
            + [(2 + 6 * i, f"mv/s03/PLC_01_NL/bg3_s{bcba[i % 4]}") for i in range(15)]
            + [(90, "mv/s03/PLC_01_NL/bg3_sb")],
            "bg2_s": [(0, "mv/s03/PLC_01_NL/bg2_sa")]
            + [(4 + 6 * i, f"mv/s03/PLC_01_NL/bg2_s{ba[i % 2]}") for i in range(15)]
            + [(90, "mv/s03/PLC_01_NL/bg2_sb")],
        }
    raise ValueError(f"Unsupported PLC_01 variant: {variant}")


def stagger_plc01_sub_bg_tracks(dec: bytes, variant: str) -> bytes:
    """Stagger Sub BG (bg4_s/bg3_s/bg2_s) swap keyframes in s03/PLC_01_{GK,KT,NL}.omv_ to 6f phases."""
    ver, frames = struct.unpack_from("<II", dec, 0)
    expected_frames, schedules = _plc01_staggered_schedules(variant)
    assert ver == 8 and frames == expected_frames, f"PLC_01_{variant}: unexpected ver={ver}, frames={frames}"

    tracks = find_omv_bg_string_tracks(dec)
    replacements: list[tuple[int, int, bytes]] = []
    matched_counts = {"bg4_s": 0, "bg3_s": 0, "bg2_s": 0}
    for start_off, end_off, entries in tracks:
        base = entries[0][1].rsplit("/", 1)[-1]
        for layer_key in ("bg4_s", "bg3_s", "bg2_s"):
            if base.startswith(layer_key):
                replacements.append((start_off, end_off, _encode_omv_string_track(schedules[layer_key])))
                matched_counts[layer_key] += 1
                break

    assert matched_counts == {"bg4_s": 2, "bg3_s": 2, "bg2_s": 2}, (
        f"PLC_01_{variant}: unexpected Sub BG track counts {matched_counts}"
    )

    buf = bytearray(dec)
    for start_off, end_off, new_blob in sorted(replacements, key=lambda x: x[0], reverse=True):
        buf[start_off:end_off] = new_blob
    return bytes(buf)


def measure_omv_sub_bg_load(dec: bytes, rom_files: dict[str, bytes]) -> dict[str, float | int]:
    """Compute per-frame peak (f > 0) and average Sub BG decompressed load for an OMV."""
    _ver, frames = struct.unpack_from("<II", dec, 0)
    tracks = find_omv_bg_string_tracks(dec)
    assert len(tracks) % 2 == 0, f"Expected paired NCGR/NSCR tracks, got {len(tracks)}"

    per_frame_bytes: dict[int, int] = {}
    per_frame_layers: dict[int, int] = {}
    per_frame_files: dict[int, int] = {}

    for idx in range(0, len(tracks), 2):
        entries_cg = tracks[idx][2]
        entries_sc = tracks[idx + 1][2]
        assert entries_cg == entries_sc, "NCGR and NSCR tracks out of sync"
        prev_s: str | None = None
        for fr, s in entries_cg:
            if fr >= frames:
                continue
            if prev_s == s:
                continue
            prev_s = s
            if "_s" not in s.rsplit("/", 1)[-1]:
                continue
            cg_sz = len(decompress_auto(rom_files[f"data/2d/{s}.NCGR_"]))
            sc_sz = len(decompress_auto(rom_files[f"data/2d/{s}.NSCR_"]))
            per_frame_bytes[fr] = per_frame_bytes.get(fr, 0) + cg_sz + sc_sz
            per_frame_layers[fr] = per_frame_layers.get(fr, 0) + 1
            per_frame_files[fr] = per_frame_files.get(fr, 0) + 2

    loop_bytes = {f: b for f, b in per_frame_bytes.items() if f > 0}
    loop_layers = {f: c for f, c in per_frame_layers.items() if f > 0}
    loop_files = {f: c for f, c in per_frame_files.items() if f > 0}
    duration_s = frames / 60.0
    return {
        "frames": frames,
        "peak_loop_bytes": max(loop_bytes.values(), default=0),
        "peak_loop_layers": max(loop_layers.values(), default=0),
        "peak_loop_files": max(loop_files.values(), default=0),
        "avg_kbs": (sum(per_frame_bytes.values()) / duration_s) / 1024.0,
        "avg_loop_kbs": (sum(loop_bytes.values()) / duration_s) / 1024.0,
    }
