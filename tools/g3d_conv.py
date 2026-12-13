"""Pure-stdlib Nitro G3D (.nsbmd / .nsbca) model swap & JNT0 animation repacker for O1 -> O2."""

import struct

from compress import decompress_auto, lz77_compress

# Direct O1 -> O2 3D character model replacements (O1 embedded TEX0 128x128 4x4, JP == KR)
O1_CHARACTER_MODELS: tuple[tuple[str, str], ...] = (
    ("data/3d/TH_Model.nsbmd_", "data/3d/mdl/CHRCNTR000.nsbmd_"),
    ("data/3d/IR_Model.nsbmd_", "data/3d/mdl/CHRCNTR010.nsbmd_"),
    ("data/3d/DK_Model.nsbmd_", "data/3d/mdl/CHRCNTR020.nsbmd_"),
    ("data/3d/AS_Model.nsbmd_", "data/3d/mdl/CHRCNTR030.nsbmd_"),
    ("data/3d/SA-SI_Model.nsbmd_", "data/3d/mdl/CHRSIDE000.nsbmd_"),
    ("data/3d/KA_Model.nsbmd_", "data/3d/mdl/CHRSIDE030.nsbmd_"),
)


def _build_ingame_slot_map() -> dict[int, int]:
    """Map O2 105-slot CHRGCHR000/030 indices to O1 GAME_Anim indices (seq_conv.py unchanged)."""
    smap = {(aid // 5) * 10 + (aid % 5): aid for aid in range(45)}
    smap[93] = 46   # TIRED (swapped with FALL)
    smap[95] = 45   # INTR
    smap[96] = 51   # GAME_OVER
    smap[97] = 47   # IDLE
    smap[104] = 49  # FALL (swapped with TIRED)
    return smap


INGAME_SLOT_MAP: dict[int, int] = _build_ingame_slot_map()

CHRLVSEL000_SLOT_MAP: dict[int, int] = {
    0: 0,    # TH_CSEL_000A
    1: 1,    # TH_CSEL_001A
    2: 2,    # TH_CSEL_002A
    3: 3,    # IR_CSEL_000A (24 -> 23)
    4: 4,    # IR_CSEL_001A (24 -> 23)
    5: 5,    # IR_CSEL_002A (24 -> 23)
    6: 6,    # DK_CSEL_000A
    7: 7,    # DK_CSEL_001A
    8: 8,    # DK_CSEL_002A
    9: 15,   # SS_CSEL_000A
    10: 16,  # SS_CSEL_001A
    11: 17,  # SS_CSEL_002A
}

CHRLVSEL030_SLOT_MAP: dict[int, int] = {
    0: 0,  # CL_CSEL_000A
    1: 1,  # CL_CSEL_001A
    2: 2,  # CL_CSEL_002A
}

# (dst_path, src_o1_path, slot_map, max_nodes, expected_slot_count)
O1_REPACK_NSBCA_SPECS: tuple[tuple[str, str, dict[int, int], int, int], ...] = (
    ("data/3d/mdl/CHRGCHR000.nsbca_", "data/3d/IR_GAME_Anim.nsbca_", INGAME_SLOT_MAP, 23, 105),
    ("data/3d/mdl/CHRGCHR030.nsbca_", "data/3d/AS_GAME_Anim.nsbca_", INGAME_SLOT_MAP, 25, 105),
    ("data/3d/mdl/CHRLVSEL000.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", CHRLVSEL000_SLOT_MAP, 23, 18),
    ("data/3d/mdl/CHRLVSEL030.nsbca_", "data/3d/AS_MENU_Anim.nsbca_", CHRLVSEL030_SLOT_MAP, 25, 3),
    # Main menu 3D animations (O1 100f dance motions: IR/SS_TITLE_000A, AS/AK_TITLE_000A)
    ("data/3d/mdl/CHRMENU000.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 18, 1: 18}, 23, 2),
    ("data/3d/mdl/CHRMENU002.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 19, 1: 19}, 23, 2),
    ("data/3d/mdl/CHRMENU003.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 19, 1: 19}, 23, 2),
    ("data/3d/mdl/CHRMENU010.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 18, 1: 18}, 23, 2),
    ("data/3d/mdl/CHRMENU012.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 19, 1: 19}, 23, 2),
    ("data/3d/mdl/CHRMENU013.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 19, 1: 19}, 23, 2),
    ("data/3d/mdl/CHRMENU020.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 18, 1: 18}, 23, 2),
    ("data/3d/mdl/CHRMENU022.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 19, 1: 19}, 23, 2),
    ("data/3d/mdl/CHRMENU023.nsbca_", "data/3d/IR_MENU_Anim.nsbca_", {0: 19, 1: 19}, 23, 2),
    ("data/3d/mdl/CHRMENU030.nsbca_", "data/3d/AS_MENU_Anim.nsbca_", {0: 3, 1: 3}, 25, 2),
    ("data/3d/mdl/CHRMENU032.nsbca_", "data/3d/AS_MENU_Anim.nsbca_", {0: 4, 1: 4}, 25, 2),
    ("data/3d/mdl/CHRMENU033.nsbca_", "data/3d/AS_MENU_Anim.nsbca_", {0: 4, 1: 4}, 25, 2),
)


def parse_nsbca_jnt0(data: bytes) -> dict:
    """Parse a decompressed NSBCA (BCA0 + single JNT0 block) and return its dictionary & entry offsets."""
    if len(data) < 20 or data[:4] != b"BCA0":
        raise ValueError(f"Invalid BCA0 magic: {data[:4]!r}")
    bom, ver, file_size, hdr_size, num_blocks = struct.unpack_from("<HHIHH", data, 4)
    if bom != 0xFEFF or num_blocks != 1 or file_size != len(data):
        raise ValueError(f"Unexpected BCA0 header: bom=0x{bom:X}, nblk={num_blocks}, sz={file_size}/{len(data)}")
    jnt_off = struct.unpack_from("<I", data, 16)[0]
    if data[jnt_off : jnt_off + 4] != b"JNT0":
        raise ValueError(f"Invalid JNT0 magic at 0x{jnt_off:X}")
    jnt_size = struct.unpack_from("<I", data, jnt_off + 4)[0]
    if jnt_off + jnt_size != len(data):
        raise ValueError(f"JNT0 size mismatch: {jnt_off}+{jnt_size} != {len(data)}")

    dict_off = jnt_off + 8
    _rev, num_entry, dict_size, _dummy, ofs_entry = struct.unpack_from("<BBHHH", data, dict_off)
    entry_off = dict_off + ofs_entry
    unit_size, ofs_name = struct.unpack_from("<HH", data, entry_off)
    if unit_size != 4:
        raise ValueError(f"Unexpected JNT0 dict unit_size={unit_size}")

    entries: list[dict] = []
    for i in range(num_entry):
        anm_off = struct.unpack_from("<I", data, entry_off + 4 + i * 4)[0]
        name = data[entry_off + ofs_name + i * 16 : entry_off + ofs_name + (i + 1) * 16].rstrip(b"\x00").decode(
            "ascii", "replace"
        )
        abs_pos = jnt_off + anm_off
        if abs_pos + 20 > len(data):
            raise ValueError(f"JNT0 entry {i} ({name}) offset 0x{anm_off:X} out of bounds")
        cat0, arev, cat1, num_frame, num_node, flag, ofs_rot3, ofs_rot5 = struct.unpack_from("<BBHHHIII", data, abs_pos)
        entries.append(
            {
                "index": i,
                "name": name,
                "offset": anm_off,
                "cat0": cat0,
                "rev": arev,
                "cat1": cat1,
                "num_frame": num_frame,
                "num_node": num_node,
                "flag": flag,
                "ofs_rot3": ofs_rot3,
                "ofs_rot5": ofs_rot5,
            }
        )

    return {
        "jnt_off": jnt_off,
        "jnt_size": jnt_size,
        "dict_size": dict_size,
        "entry_off": entry_off,
        "num_entry": num_entry,
        "entries": entries,
    }


def _relocate_jnt_anm_block(
    block: bytes,
    delta: int,
    max_nodes: int,
    jnt_size_bound: int,
    new_aoff: int,
) -> bytes:
    """Shift pool-relative offsets inside a NNSG3dResJntAnm header+tags block by `delta` and clamp numNode."""
    buf = bytearray(block)
    _cat0, _arev, _cat1, _nf, orig_nn, _flg, ofs_rot3, ofs_rot5 = struct.unpack_from("<BBHHHIII", buf, 0)
    new_rot3 = ofs_rot3 + delta
    new_rot5 = ofs_rot5 + delta
    if not (0 <= new_aoff + new_rot3 <= jnt_size_bound and 0 <= new_aoff + new_rot5 <= jnt_size_bound):
        raise ValueError(f"Relocated rot3/rot5 out of bounds: {new_rot3}, {new_rot5}")
    struct.pack_into("<II", buf, 12, new_rot3, new_rot5)

    # Walk ALL original node SRT tags so every pool offset is relocated cleanly
    tags = struct.unpack_from(f"<{orig_nn}H", buf, 20) if orig_nn > 0 else ()
    for tag_off in tags:
        pos = tag_off
        info = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        if not (info & 1):  # not IDENTITY
            if not (info & 6):  # T present (not IDENTITY_T / BASE_T)
                for bit in (8, 16, 32):
                    if info & bit:
                        pos += 4
                    else:
                        old_off = struct.unpack_from("<I", buf, pos + 4)[0]
                        new_off = old_off + delta
                        if not (0 <= new_aoff + new_off < jnt_size_bound):
                            raise ValueError(f"Relocated T offset out of bounds: 0x{new_aoff + new_off:X}")
                        struct.pack_into("<I", buf, pos + 4, new_off)
                        pos += 8
            if not (info & 0xC0):  # R present (not IDENTITY_R / BASE_R)
                if info & 0x100:
                    pos += 4
                else:
                    old_off = struct.unpack_from("<I", buf, pos + 4)[0]
                    new_off = old_off + delta
                    if not (0 <= new_aoff + new_off < jnt_size_bound):
                        raise ValueError(f"Relocated R offset out of bounds: 0x{new_aoff + new_off:X}")
                    struct.pack_into("<I", buf, pos + 4, new_off)
                    pos += 8
            if not (info & 0x600):  # S present (not IDENTITY_S / BASE_S)
                for bit in (0x800, 0x1000, 0x2000):
                    if info & bit:
                        pos += 8
                    else:
                        old_off = struct.unpack_from("<I", buf, pos + 4)[0]
                        new_off = old_off + delta
                        if not (0 <= new_aoff + new_off < jnt_size_bound):
                            raise ValueError(f"Relocated S offset out of bounds: 0x{new_aoff + new_off:X}")
                        struct.pack_into("<I", buf, pos + 4, new_off)
                        pos += 8

    # Clamp numNode to prevent 2-byte heap overflow in O2 NNSi_G3dAnmObjInitNsBca (resMdl->numNode == 23)
    if orig_nn > max_nodes:
        struct.pack_into("<H", buf, 6, max_nodes)

    return bytes(buf)


def repack_nsbca_jnt0(
    o2_template_dec: bytes,
    o1_src_dec: bytes,
    slot_map: dict[int, int],
    max_nodes: int,
) -> bytes:
    """Repack O2 NSBCA using O2's JNT0 NNSG3dResDict + DUMMY slots and O1 NNSG3dResJntAnm blocks."""
    tpl = parse_nsbca_jnt0(o2_template_dec)
    src = parse_nsbca_jnt0(o1_src_dec)

    src_joff = src["jnt_off"]
    src_jsz = src["jnt_size"]
    src_entries = src["entries"]
    if not src_entries:
        raise ValueError("Source O1 NSBCA has no JNT0 entries")

    # Shared animation data pool in O1 JNT0 starts at ofs_rot3 of every entry
    src_pool_start = src_entries[0]["offset"] + src_entries[0]["ofs_rot3"]
    src_rot5_abs = src_entries[0]["offset"] + src_entries[0]["ofs_rot5"]
    src_rot5_rel_pool = src_rot5_abs - src_pool_start
    for e in src_entries:
        if e["offset"] + e["ofs_rot3"] != src_pool_start or e["offset"] + e["ofs_rot5"] != src_rot5_abs:
            raise ValueError(f"Unexpected non-uniform pool start in source entry {e['index']}")

    # Compute exact byte slice of each source NNSG3dResJntAnm header+tags block
    src_blocks: list[tuple[int, bytes]] = []
    for i, e in enumerate(src_entries):
        start = e["offset"]
        end = src_entries[i + 1]["offset"] if i + 1 < len(src_entries) else src_pool_start
        src_blocks.append((start, o1_src_dec[src_joff + start : src_joff + end]))

    src_pool = o1_src_dec[src_joff + src_pool_start : src_joff + src_jsz]

    # Copy O2 BCA0 header + JNT0 header + NNSG3dResDict verbatim
    tpl_joff = tpl["jnt_off"]
    dict_end_in_jnt = 8 + tpl["dict_size"]
    header_prefix = bytearray(o2_template_dec[: tpl_joff + dict_end_in_jnt])
    while (len(header_prefix) - tpl_joff) % 4 != 0:
        header_prefix.append(0)

    # First pass: compute aligned new offsets inside JNT0 for all slots
    tpl_entries = tpl["entries"]
    cur_off = len(header_prefix) - tpl_joff
    new_offs: list[int] = []
    raw_items: list[tuple[bool, int, bytes]] = []  # (is_mapped, src_aoff, raw_block)
    for i, te in enumerate(tpl_entries):
        new_offs.append(cur_off)
        if i in slot_map:
            src_idx = slot_map[i]
            src_aoff, blk = src_blocks[src_idx]
            pad = (-len(blk)) & 3
            raw_items.append((True, src_aoff, blk + b"\x00" * pad))
            cur_off += len(blk) + pad
        else:
            # Emit a clean 20-byte DUMMY NNSG3dResJntAnm header (nf=0, nn=0, flg=0) for all unmapped slots
            dummy_blk = struct.pack("<BBHHHIII", 0x4A, 0, 0x4341, 0, 0, 0, 0, 0)
            raw_items.append((False, 0, dummy_blk))
            cur_off += 20

    dst_pool_start = cur_off
    new_jnt_size = dst_pool_start + len(src_pool)
    new_file_size = tpl_joff + new_jnt_size

    # Second pass: relocate offsets in mapped blocks & update DUMMY rot3/rot5
    body_parts: list[bytes] = []
    for i, (is_mapped, src_aoff, blk) in enumerate(raw_items):
        new_aoff = new_offs[i]
        if is_mapped:
            delta = (dst_pool_start - new_aoff) - (src_pool_start - src_aoff)
            body_parts.append(_relocate_jnt_anm_block(blk, delta, max_nodes, new_jnt_size, new_aoff))
        else:
            dbuf = bytearray(blk)
            struct.pack_into("<II", dbuf, 12, dst_pool_start - new_aoff, dst_pool_start + src_rot5_rel_pool - new_aoff)
            body_parts.append(bytes(dbuf))

    # Patch dictionary entry offsets and BCA0/JNT0 sizes
    entry_off_abs = tpl["entry_off"]
    for i, new_aoff in enumerate(new_offs):
        struct.pack_into("<I", header_prefix, entry_off_abs + 4 + i * 4, new_aoff)
    struct.pack_into("<I", header_prefix, 8, new_file_size)
    struct.pack_into("<I", header_prefix, tpl_joff + 4, new_jnt_size)

    return bytes(header_prefix) + b"".join(body_parts) + src_pool


def patch_o1_character_models_and_anims(
    r1_files: dict[str, bytes],
    r2_files: dict[str, bytes],
) -> tuple[int, int]:
    """Replace 6 O2 character NSBMDs and repack 18 O2 NSBCAs (in-game, lvsel, menu) with O1 assets."""
    for src_path, dst_path in O1_CHARACTER_MODELS:
        r2_files[dst_path] = lz77_compress(decompress_auto(r1_files[src_path]))

    src_cache: dict[str, bytes] = {}
    for dst_path, src_path, slot_map, max_nodes, exp_slots in O1_REPACK_NSBCA_SPECS:
        if src_path not in src_cache:
            src_cache[src_path] = decompress_auto(r1_files[src_path])
        o2_tpl = decompress_auto(r2_files[dst_path])
        repacked = repack_nsbca_jnt0(o2_tpl, src_cache[src_path], slot_map, max_nodes)
        parsed = parse_nsbca_jnt0(repacked)
        assert parsed["num_entry"] == exp_slots, f"{dst_path}: expected {exp_slots} slots, got {parsed['num_entry']}"
        r2_files[dst_path] = lz77_compress(repacked)

    # CHRGCHR009 / CHRGCHR039 copies are synchronized by build_port.py's CHRGCHR*9 loop
    return len(O1_CHARACTER_MODELS), len(O1_REPACK_NSBCA_SPECS) + 2
