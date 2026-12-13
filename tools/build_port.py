"""Master ROM builder: ports Ouendan 1's 15 single-player stages onto Ouendan 2."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from compress import blz_decompress, decompress_auto, lz77_compress
from g3d_conv import patch_o1_character_models_and_anims
from nds_rom import NdsRom
from oml_conv import (
    convert_aux_oml,
    convert_stage_oml_v1_to_v3,
    find_omv_bg_string_tracks,
    measure_omv_sub_bg_load,
    parse_oml,
    serialize_oml,
    stagger_plc01_sub_bg_tracks,
)
from sdat import (
    SdatArchive,
    downsample_swar_adpcm,
    import_o1_tutorial_audio,
    restore_difficulty_select_voices,
    restore_title_slide_se,
)
from seq_conv import convert_seq_v9_to_v13, extract_demo_seq_v13, parse_seq
from ui_conv import (
    O1_HK_LAYOUT_TABLE,
    O2_HK_LAYOUT_TABLE_ORIG,
    convert_o1_hk_to_o2_hk,
    extract_o1_song_titles,
    hide_lvsel_btn_duplicate_label,
    normalize_obj_m_skipbtn_slot,
    patch_hiscr_char,
    patch_localized_3d_hud,
    patch_mvs_mcoop_song_atlas,
    patch_o1_gameplay_textures,
    patch_o1_hk_stamp,
    patch_o1_hk_top_and_bg,
    patch_o1_lvsel_and_menu_fg,
    patch_o1_main_menu_bg,
    patch_o1_number_fonts,
    patch_o1_rank_screen,
    patch_o1_saving_bg,
    patch_o1_stgsel_top_bg,
    patch_replay_mgr1,
    patch_replay_mgr2_icons,
    remap_obj_palettes,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_O1 = str(PROJECT_ROOT / "Osu! Tatakae! Ouendan (J).nds")
DEFAULT_O2 = str(PROJECT_ROOT / "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds")
DEFAULT_OUT = str(PROJECT_ROOT / "Ouendan1_in_Ouendan2.nds")

DIFFS = ("e", "n", "h", "x")

USAGE_HINT = "Usage: python3 tools/build_port.py --o1 <O1.nds> --o2 <O2.nds> --output <out.nds>"
VERIFIED_ROM_SHA256 = {
    "AOSJ": {
        "729b8676a150a064cd83a22cf34aeeafc71f0cb90e5ed7a39e1ab87d45bb26db": "Ouendan 1 (JP)",
        "036fa395701878a4e36f118ac4796f6419f428b578756527b475a726d6a9fb31": "Ouendan 1 (KR patch)",
    },
    "AO2J": {
        "22c81d400ef0713638ee6d8a6a24a19ab3fcb76239117896c6ea9a5cfa83dd03": "Ouendan 2 (JP)",
    },
}


def validate_input_rom(path: str, expected_gamecode: str, arg_name: str) -> str:
    """Validate input NDS ROM existence, header size, GameCode, and soft-check SHA-256."""
    if not os.path.isfile(path):
        print(f"Error: {arg_name} ROM file not found: {path}", file=sys.stderr)
        print(USAGE_HINT, file=sys.stderr)
        sys.exit(1)

    file_size = os.path.getsize(path)
    if file_size < 0x200:
        print(
            f"Error: {arg_name} file is too small to be a valid NDS ROM ({file_size} bytes < 512 bytes): {path}",
            file=sys.stderr,
        )
        print(USAGE_HINT, file=sys.stderr)
        sys.exit(1)

    with open(path, "rb") as f:
        header = f.read(0x200)
    gamecode_raw = header[0x0C:0x10]
    gamecode = "".join(chr(b) if 0x20 <= b < 0x7F else "?" for b in gamecode_raw)
    if gamecode != expected_gamecode:
        if (expected_gamecode == "AOSJ" and gamecode == "AO2J") or (
            expected_gamecode == "AO2J" and gamecode == "AOSJ"
        ):
            print(
                f"Error: {arg_name} appears to have O1 and O2 swapped "
                f"(got GameCode '{gamecode}', expected '{expected_gamecode}'): {path}",
                file=sys.stderr,
            )
            print(
                "Hint: pass Ouendan 1 (AOSJ) to --o1 and Ouendan 2 (AO2J) to --o2.",
                file=sys.stderr,
            )
        else:
            print(
                f"Error: {arg_name} has unexpected NDS GameCode '{gamecode}' "
                f"(expected '{expected_gamecode}'): {path}",
                file=sys.stderr,
            )
        print(USAGE_HINT, file=sys.stderr)
        sys.exit(1)

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
    if digest not in VERIFIED_ROM_SHA256.get(expected_gamecode, {}):
        print(
            f"Warning: {arg_name} SHA-256 ({digest}) does not match a verified dump "
            f"(trimmed or custom-patched ROM?). Continuing build..."
        )
    return digest

# Track C binary/GUI patches: (offset, O2 original, patched)
TRACK_C_OV1_PATCHES = (
    (0x0C1C, 0xE3A0304E, 0xE3A03040),  # 0x020A8CBC rank-up score: mov r3, #78 -> #64
    (0x0C20, 0xE3A02F4A, 0xE3A02F4D),  # 0x020A8CC0 rank-up score:     mov r2, #296 -> #308
)
TRACK_C_OV2_PATCHES = (
    (0x18A0, 0xEA00005D, 0xE1A00000),  # 0x020A9940 b 0x020A9ABC -> nop (default gallery_top focus: BTN_INTER)
    (0x1B44, 0x0A000004, 0xEA000004),  # 0x020A9BE4 beq 0x020A9BFC -> b 0x020A9BFC (block BTN_SUPER state=7)
)
# gallery_top.gui BTN_SUPER (GUI_CTRL @ 0x059F): pos (+0x05AF) -> (-256,-256), flags (+0x05B7) 0x0904 -> 0x0922,
# plus gallery_top_main.lua SetCtrlPos(pBtnSuper, 78.0, 267.0) doubles (+0x039E, +0x03A7) -> (-256.0, -256.0).
GALLERY_TOP_GUI_PATCHES = (
    (0x05AF, bytes.fromhex("0000050000500f00"), bytes.fromhex("0000f0ff0000f0ff")),
    (0x05B7, bytes.fromhex("04090000"), bytes.fromhex("22090000")),
    (0x039E, struct.pack("<d", 78.0), struct.pack("<d", -256.0)),
    (0x03A7, struct.pack("<d", 267.0), struct.pack("<d", -256.0)),
)
# Track E binary patches: O1 12-rank thresholds/cap (max=11) + OV2 rank screen bottom layout & remaining score
O2_RANK_THRESHOLDS_ORIG = (
    400000, 1500000, 3000000, 6000000, 10000000, 15000000,
    20000000, 25000000, 35000000, 50000000, 70000000, 100000000,
)
O1_RANK_THRESHOLDS = (
    400000, 1200000, 2500000, 5000000, 8000000, 12000000,
    17000000, 25000000, 35000000, 45000000, 60000000, 0x7FFFFFFF,
)
TRACK_E_ARM9_PATCHES = (
    (0x57948, 0x13A0000C, 0x13A0000B),  # 0x02057948 movne r0, #12 -> #11
    (0x57954, 0xE3A0500C, 0xE3A0500B),  # 0x02057954 mov   r5, #12 -> #11
    (0x57990, 0xE354000C, 0xE354000B),  # 0x02057990 cmp   r4, #12 -> #11
    (0x83CF8, 0xE350000C, 0xE350000B),  # 0x02083CF8 cmp   r0, #12 -> #11
)
TRACK_E_OV1_PATCHES = (
    (0x0BD4, 0xE355000C, 0xE355000B),  # 0x020A8C74 cmp r5, #12 -> #11
    (0x0DB8, 0xE350000C, 0xE350000B),  # 0x020A8E58 cmp r0, #12 -> #11
)
TRACK_E_OV2_PATCHES = (
    (0x345C, 0xE354000C, 0xE354000B),  # 0x020AB4FC cmp r4, #12 -> #11 (rank_bg_b2 max-rank BG)
    (0x35C0, 0xE3A00040, 0xE3A0007E),  # 0x020AB660 Score1 X: mov r0, #64 -> #126 (126..230 @ spacing 9)
    (0x35C8, 0xE28000DF, 0xE280009D),  # 0x020AB668 Score1 Y: add r0, r0, #223 (287) -> #157 (283 = 192+91)
    (0x3608, 0xE3A00041, 0xE3A0002F),  # 0x020AB6A8 Score2 X: mov r0, #65 -> #47 (47..151 @ spacing 9)
    (0x3610, 0xE3A00F57, 0xE2800F49),  # 0x020AB6B0 Score2 Y: mov r0, #348 -> add r0, r0, #292 (339 = 192+147)
    (0x3644, 0xE0851000, 0xE1A01005),  # 0x020AB6E4 Score2 val: add r1, r5, r0 -> mov r1, r5 (remaining score)
    (0x3650, 0xE354000C, 0xE354000B),  # 0x020AB6F0 cmp r4, #12 -> #11 (hide Score2 at max rank 11)
    (0x3728, 0xE3A00A9A, 0xE3A00A8C),  # 0x020AB7C8 Plate Y: mov r0, #0x9A000 (154) -> #0x8C000 (140, y=36..68)
)


def _arm_bl(src_va: int, dst_va: int) -> int:
    """Encode ARM unconditional BL instruction (0xEBxxxxxx) from src_va to dst_va."""
    diff = dst_va - (src_va + 8)
    assert diff % 4 == 0 and -(1 << 25) <= diff < (1 << 25), f"BL out of range: 0x{src_va:X} -> 0x{dst_va:X}"
    return 0xEB000000 | ((diff >> 2) & 0x00FFFFFF)


# OV2 gallery cutscene replay hooks & appended code cave (+0x7940..+0x79C0, ram 0x020AF9E0..0x020AFA60):
# - Entry hook (+0x5D38 = 0x020ADDD8): unload menu sound mode 2 via 0x02062CF0(0) before LoadOML so block/7 BANK[49] fits.
# - Exit hook (+0x5BA0 = 0x020ADC40): reset menu DISPCNT/BLDCNT/scroll (0x02054534), restore SUB WINOUT=0x1F (0x0203AB0C),
#   reload menu/glry_bg_b & menu/glry_bg_t (0x020546D4), then call original SetState(this, 0) (0x020AD820 -> 0x02062CF0(2)).
OV2_RAM_BASE = 0x020A80A0
OV2_ORIG_SIZE = 0x7940
OV2_CAVE_VA = OV2_RAM_BASE + OV2_ORIG_SIZE  # 0x020AF9E0
OV2_CAVE_ENTRY_VA = OV2_CAVE_VA             # 0x020AF9E0 (+0x7940)
OV2_CAVE_EXIT_VA = OV2_CAVE_VA + 0x14       # 0x020AF9F4 (+0x7954)
OV2_GALLERY_REPLAY_HOOKS = (
    (0x5D38, 0xE3A00048, _arm_bl(OV2_RAM_BASE + 0x5D38, OV2_CAVE_ENTRY_VA)),  # 0x020ADDD8 mov r0,#0x48 -> bl cave_entry
    (0x5BA0, 0xEBFFFEF6, _arm_bl(OV2_RAM_BASE + 0x5BA0, OV2_CAVE_EXIT_VA)),   # 0x020ADC40 bl 0x020AD820 -> bl cave_exit
)
OV2_GALLERY_REPLAY_CAVE = struct.pack(
    "<32I",
    # cave_entry @ 0x020AF9E0 (+0x7940):
    0xE92D4000,                              # push {lr}
    0xE3A00000,                              # mov  r0, #0
    _arm_bl(0x020AF9E8, 0x02062CF0),         # bl   0x02062CF0 (NNS_SndHeapLoadState(heap,1) + mode=0)
    0xE3A00048,                              # mov  r0, #0x48 (original inst at 0x020ADDD8)
    0xE8BD8000,                              # pop  {pc}
    # cave_exit @ 0x020AF9F4 (+0x7954):
    0xE92D4010,                              # push {r4, lr}
    0xE24DD008,                              # sub  sp, sp, #8
    0xE1A04000,                              # mov  r4, r0 (this)
    _arm_bl(0x020AFA00, 0x02054534),         # bl   0x02054534 (reset menu DISPCNT/BLDCNT/BG scroll)
    0xE59F003C,                              # ldr  r0, [pc, #0x3C] ; =0x0209D4D4
    0xE5900000,                              # ldr  r0, [r0, #0]    ; MainEngine
    0xE2800064,                              # add  r0, r0, #0x64   ; MainEngine + 0x64
    0xE3A01001,                              # mov  r1, #1          ; Sub engine
    0xE3A0201F,                              # mov  r2, #0x1F       ; BG0..3 + OBJ
    0xE3A03001,                              # mov  r3, #1          ; color special effect enable
    0xE58D1000,                              # str  r1, [sp, #0]    ; immediate HW write = 1
    _arm_bl(0x020AFA20, 0x0203AB0C),         # bl   0x0203AB0C (SetWinOut)
    0xE59F0020,                              # ldr  r0, [pc, #0x20] ; =0x020AF757 ("menu/glry_bg_b")
    0xE59F1020,                              # ldr  r1, [pc, #0x20] ; =0x020AF766 ("menu/glry_bg_t")
    0xE3A02000,                              # mov  r2, #0
    _arm_bl(0x020AFA30, 0x020546D4),         # bl   0x020546D4 (reload gallery BGs)
    0xE1A00004,                              # mov  r0, r4
    0xE3A01000,                              # mov  r1, #0
    _arm_bl(0x020AFA3C, 0x020AD820),         # bl   0x020AD820 (SetState(this, 0) -> 0x02062CF0(2))
    0xE28DD008,                              # add  sp, sp, #8
    0xE8BD8010,                              # pop  {r4, pc}
    # literal pool @ 0x020AFA48:
    0x0209D4D4,                              # MainEngine ptr
    0x020AF757,                              # "menu/glry_bg_b"
    0x020AF766,                              # "menu/glry_bg_t"
    # 32-byte alignment padding (total 0x80 bytes -> OV2 size 0x79C0):
    0x00000000,
    0x00000000,
    0x00000000,
)
OV2_NEW_SIZE = OV2_ORIG_SIZE + len(OV2_GALLERY_REPLAY_CAVE)  # 0x79C0 (< OV5/OV6 0x020B0CC0)
# O2 ARM9 0x92020 stage table reordered sequentially to match O1 stages 1..15 -> CALL_S* (201 + idx).
O1_STAGE_TO_O2_CALL_ID = {st: 200 + st for st in range(1, 16)}

# Cross-stage 2D folders referenced by O1 stage OMVs that do not collide with O2
NON_COLLIDING_EXTRA_2D_PREFIXES = (
    "data/2d/mv/m01/KNA_06_BDa/",
    "data/2d/mv/m01/KNA_07_GD/",
    "data/2d/mv/m03/ED_06_a/",
    "data/2d/mv/m04/ED_11_a/",
    "data/2d/mv/m04/ED_11_b/",
    "data/2d/mv/m04/ED_11_c/",
    "data/2d/mv/m04/ED_11_d/",
    "data/2d/mv/m04/KNA_02/",
    "data/2d/mv/m04/KNA_05_GDa/",
    "data/2d/mv/s00/ST_01/",
)

# Colliding O1 2D folders -> relocated inside O1 stage directories (same string length: 13 bytes)
RELOCATE_2D_PATHS = {
    "mv/m02/KNA_01": "mv/s13/M02K01",
    "mv/m04/KNA_04": "mv/s04/KNA_04",
}


def fix_omv_main_brightness(dec: bytes, sentinel_val: int = 0) -> tuple[bytes, bool]:
    """Replace O1 OMV Track 2 (Main screen) no-op brightness sentinel (>16) at frame 0 with sentinel_val."""
    ver, _frames = struct.unpack_from("<II", dec, 0)
    if ver not in (8, 9):
        return dec, False
    pos = 8
    for _ in range(2):
        cnt = struct.unpack_from("<I", dec, pos + 1)[0]
        pos += 5 + cnt * 8
    cnt2 = struct.unpack_from("<I", dec, pos + 1)[0]
    if cnt2 == 1:
        fr, val = struct.unpack_from("<Ii", dec, pos + 5)
        if fr == 0 and val > 16:
            buf = bytearray(dec)
            struct.pack_into("<i", buf, pos + 9, sentinel_val)
            return bytes(buf), True
    return dec, False


def convert_o1_omv(raw_omv: bytes, mbr_sentinel: int = 0) -> bytes:
    """Decompress O1 OMV if needed, relocate colliding 2D paths, fix Main brightness, and recompress."""
    dec = decompress_auto(raw_omv)
    changed = False
    for old_p, new_p in RELOCATE_2D_PATHS.items():
        ob = old_p.encode("ascii")
        nb = new_p.encode("ascii")
        assert len(ob) == len(nb)
        if ob in dec:
            dec = dec.replace(ob, nb)
            changed = True
    dec, bright_changed = fix_omv_main_brightness(dec, sentinel_val=mbr_sentinel)
    if not (changed or bright_changed):
        return raw_omv
    return lz77_compress(dec)


# Ending OMV white-fade SBr curves (every count>=2 track MUST end with terminal hold last_kf == frames)
_WHITE_IN_SBR = [(0, 16), (2, 12), (4, 8), (6, 4), (8, 0)]
_SP04A_WHITE_OUT_SBR = [
    (0, 0), (3, 1), (6, 2), (9, 3), (12, 4), (15, 5),
    (18, 7), (21, 9), (24, 11), (27, 13), (30, 16), (60, 16),
]
_SP08_WHITE_OUT_SBR = [
    (0, 0), (48, 0), (51, 1), (54, 2), (57, 3), (60, 4), (63, 5),
    (66, 7), (69, 9), (72, 11), (75, 13), (78, 16), (120, 16),
]
_SP09_10_WHITE_INOUT_SBR = _WHITE_IN_SBR + _SP08_WHITE_OUT_SBR[1:]

SP01_SBR_FADE_IN = [(f, round(-16 * (12 - f) / 12)) for f in range(13)] + [(150, 0)]
ENDING_SBR_PATCHES: dict[str, tuple[list[tuple[int, int]], bool]] = {
    # path: (new SBr keyframes, clear_sbld_to_noop)
    "data/mov/s15/SP_01.omv_": (SP01_SBR_FADE_IN, False),
    **{f"data/mov/s15/SP_04_a{d}.omv_": (_SP04A_WHITE_OUT_SBR, True) for d in DIFFS},
    "data/mov/s15/SP_05.omv_": (_WHITE_IN_SBR + [(195, 0)], False),
    "data/mov/s15/SP_08.omv_": (_SP08_WHITE_OUT_SBR, True),
    **{f"data/mov/s15/{n}.omv_": (_SP09_10_WHITE_INOUT_SBR, True) for n in ("SP_09", "SP_10", "SP_10_b", "SP_10_c")},
    "data/mov/s15/SP_11.omv_": (_WHITE_IN_SBR + [(165, 0)], False),
}


def fix_sp04n_bg2_tracks(dec: bytes) -> bytes:
    """Extend s15/SP_04n.omv_ BG[2] NCGR/NSCR tracks with 168/174/210 keyframes matching SP_04e."""
    ver, frames = struct.unpack_from("<II", dec, 0)
    assert ver == 8 and frames == 210, f"SP_04n: unexpected ver={ver}, frames={frames}"
    tracks = find_omv_bg_string_tracks(dec)
    replacements: list[tuple[int, int, bytes]] = []
    for start_off, end_off, entries in tracks:
        if len(entries) == 29 and entries[-1] == (165, "mv/s15/SP_03/bg1_sb"):
            new_entries = entries[:-1] + [
                (168, "mv/s15/SP_03/bg1_sa"),
                (174, "mv/s15/SP_03/bg1_sb"),
                (210, "mv/s15/SP_03/bg1_sb"),
            ]
            blob = bytearray(b"\x00")
            blob.extend(struct.pack("<I", len(new_entries)))
            for fr, s in new_entries:
                blob.extend(struct.pack("<I", fr))
                blob.extend(s.encode("ascii").ljust(24, b"\x00"))
            replacements.append((start_off, end_off, bytes(blob)))
    assert len(replacements) == 2, f"SP_04n: expected 2 BG[2] tracks, got {len(replacements)}"
    buf = bytearray(dec)
    for start_off, end_off, new_blob in sorted(replacements, key=lambda x: x[0], reverse=True):
        buf[start_off:end_off] = new_blob
    return bytes(buf)


def patch_omv_sbr_track(dec: bytes, new_entries: list[tuple[int, int]]) -> bytes:
    """Replace Track 3 (SBr) keyframes in an OMV v8/v9 stream."""
    ver, _frames = struct.unpack_from("<II", dec, 0)
    assert ver in (8, 9), f"Unexpected OMV ver={ver}"
    pos = 8
    for _ in range(3):
        cnt = struct.unpack_from("<I", dec, pos + 1)[0]
        pos += 5 + cnt * 8
    flag = dec[pos]
    cnt = struct.unpack_from("<I", dec, pos + 1)[0]
    old_entries = [struct.unpack_from("<Ii", dec, pos + 5 + i * 8) for i in range(cnt)]
    assert old_entries == [(0, 0)], f"Unexpected SBr entries: {old_entries}"
    new_blob = bytearray([flag])
    new_blob.extend(struct.pack("<I", len(new_entries)))
    for fr, val in new_entries:
        new_blob.extend(struct.pack("<Ii", fr, val))
    buf = bytearray(dec)
    buf[pos : pos + 5 + cnt * 8] = new_blob
    return bytes(buf)


def clear_omv_sbld_track(dec: bytes) -> bytes:
    """Replace Track 5 (S_BLD) white-fade keyframes with single no-op (0, 0, 0, 0, 0, 0) when migrated to SBr."""
    ver, _frames = struct.unpack_from("<II", dec, 0)
    assert ver in (8, 9), f"Unexpected OMV ver={ver}"
    pos = 8
    for _ in range(4):  # T0, T1, MBr, SBr
        cnt = struct.unpack_from("<I", dec, pos + 1)[0]
        pos += 5 + cnt * 8
    m_cnt = struct.unpack_from("<I", dec, pos + 1)[0]
    pos += 5 + m_cnt * 12
    flag = dec[pos]
    cnt = struct.unpack_from("<I", dec, pos + 1)[0]
    entries = [struct.unpack_from("<IIBBBB", dec, pos + 5 + i * 12) for i in range(cnt)]
    assert cnt >= 2 and all(e[1] == 2 for e in entries), f"Expected S_BLD mode=2 white fade, got {entries[:2]}"
    new_blob = bytearray([flag])
    new_blob.extend(struct.pack("<I", 1))
    new_blob.extend(struct.pack("<IIBBBB", 0, 0, 0, 0, 0, 0))
    buf = bytearray(dec)
    buf[pos : pos + 5 + cnt * 12] = new_blob
    return bytes(buf)


def assert_ending_omv_invariants(dec: bytes, label: str) -> None:
    """Verify MBr==0, O1 T0 letterbox mask preserved (0x10, SP_12 0x11), and all count>=2 tracks hold >= frames."""
    ver, frames = struct.unpack_from("<II", dec, 0)
    assert ver in (8, 9), f"{label}: unexpected ver={ver}"
    expected_t0_low = 0x11 if label.endswith("/SP_12.omv_") else 0x10
    pos = 8
    for t_idx, t_name in enumerate(("T0", "T1", "MBr", "SBr", "M_BLD", "S_BLD")):
        cnt = struct.unpack_from("<I", dec, pos + 1)[0]
        stride = 8 if t_idx < 4 else 12
        pos += 5
        if t_idx == 0:
            for i in range(cnt):
                val = struct.unpack_from("<I", dec, pos + i * 8 + 4)[0]
                assert (val & 0xFF) == expected_t0_low, (
                    f"{label}: T0[{i}]=0x{val:06X} lower byte != 0x{expected_t0_low:02X}"
                )
        elif t_idx == 2:
            mbr_ents = [struct.unpack_from("<Ii", dec, pos + i * 8) for i in range(cnt)]
            assert mbr_ents == [(0, 0)], f"{label}: MBr expected [(0, 0)], got {mbr_ents}"
        if t_idx >= 2 and cnt >= 2:
            last_kf = struct.unpack_from("<I", dec, pos + (cnt - 1) * stride)[0]
            assert last_kf >= frames, f"{label}: {t_name} count={cnt} last_kf={last_kf} < frames={frames}"
        pos += cnt * stride


def fix_ki01_subbg0_overflow(raw_omv: bytes) -> bytes:
    """Replace hidden BG[0] frame-0 bg10_s(h) refs in KI_01 with small bg0_s to avoid Sub BG VRAM overflow."""
    dec = bytearray(decompress_auto(raw_omv))
    new = b"mv/s00/KI_01/bg0_s".ljust(24, b"\x00")
    assert bytes(dec[0x03B2 : 0x03B2 + 24]) == b"mv/s00/KI_01/bg10_sh".ljust(24, b"\x00")
    assert bytes(dec[0x040B : 0x040B + 24]) == b"mv/s00/KI_01/bg10_s".ljust(24, b"\x00")
    dec[0x03B2 : 0x03B2 + 24] = new
    dec[0x040B : 0x040B + 24] = new
    assert bytes(dec[0x051C : 0x051C + 20]) == b"mv/s00/KI_01/bg10_sh"
    assert bytes(dec[0x05C9 : 0x05C9 + 19]) == b"mv/s00/KI_01/bg10_s"
    return lz77_compress(bytes(dec))


def parse_stage_list(spec: str) -> list[int]:
    if spec.strip().lower() == "all":
        return list(range(1, 16))
    stages = sorted({int(x.strip()) for x in spec.split(",") if x.strip()})
    for s in stages:
        if not 1 <= s <= 15:
            raise ValueError(f"Stage must be in 1..15, got {s}")
    return stages


def collect_preserved_o2_assets(r2: NdsRom) -> set[str]:
    """Collect O2 OMV and 2D files referenced by OS15B and OSB01..03 so stage cleanup keeps them."""
    lower2 = {k.lower(): k for k in r2.files}
    keep: set[str] = set()
    for slot in ("OS15B", "OSB01", "OSB02", "OSB03"):
        omls = [f"data/seq/{slot}.oml_", f"data/mov/intro/{slot}.oml_", f"data/mov/govr/{slot}.oml_"] + [
            p for p in r2.files if p.startswith(f"data/mov/clr/{slot}_")
        ]
        if slot == "OS15B":
            omls.append("data/mov/outro/OS15B.oml_")
        for op in omls:
            oml = parse_oml(decompress_auto(r2.files[op]))
            for mv in oml.movies:
                for mn in ([mv.replace("!", d) for d in DIFFS] if "!" in mv else [mv]):
                    kl = f"data/mov/{mn}.omv_".lower()
                    if kl in lower2:
                        rk = lower2[kl]
                        keep.add(rk)
                        dec = decompress_auto(r2.files[rk])
                        for m in re.finditer(rb"(mv/[a-zA-Z0-9_/-]+)", dec):
                            pref = ("data/2d/" + m.group(1).decode("ascii")).lower()
                            for kl2, rk2 in lower2.items():
                                if kl2.startswith(pref):
                                    keep.add(rk2)
    return keep


def build_port(o1_path: str, o2_path: str, out_path: str, stages: list[int]) -> dict:
    validate_input_rom(o1_path, "AOSJ", "--o1")
    validate_input_rom(o2_path, "AO2J", "--o2")
    print(f"Loading O1: {o1_path}")
    r1 = NdsRom.from_file(o1_path)
    print(f"Loading O2: {o2_path}")
    r2 = NdsRom.from_file(o2_path)
    keep_o2 = collect_preserved_o2_assets(r2)

    # Ending SP_01..SP_13 OMVs referenced by block/7_{e,n,h,x}.oml_ (MBr=0, O1 T0 0x10/0x11 preserved, SBr fades)
    o1_end_oml_parsed = parse_oml(decompress_auto(r1.files["data/mov/misc/end.oml_"]))
    ending_sp_omvs: set[str] = set()
    for mv in o1_end_oml_parsed.movies:
        for mn in ([mv.replace("!", d) for d in DIFFS] if "!" in mv else [mv]):
            ending_sp_omvs.add(f"data/mov/{mn}.omv_")
    assert len(ending_sp_omvs) == 22, f"Unexpected ending SP OMV count: {len(ending_sp_omvs)}"
    sp04_omvs = {f"data/mov/s15/SP_04{d}.omv_" for d in DIFFS}
    plc01_omvs = {f"data/mov/s03/PLC_01_{v}.omv_": v for v in ("GK", "KT", "NL")}

    # 1. Port per-stage files
    seq_count = 0
    oml_count = 0
    omv_count = 0

    for st in stages:
        s_tag = f"s{st:02d}"
        o2_slot = f"OS{st:02d}" if st < 15 else "OS15A"
        clr_slot = f"OS{st:02d}" if st < 15 else "OS15"

        # 1a. Charts (.seq_)
        o1_oml_dec = decompress_auto(r1.files[f"data/seq/{s_tag}.oml_"])
        o1_oml_parsed = parse_oml(o1_oml_dec)
        ct01_times = [
            ev[0]
            for ev in o1_oml_parsed.events
            if 0 <= ev[1] < len(o1_oml_parsed.movies) and "ct01!" in o1_oml_parsed.movies[ev[1]].lower()
        ]
        ct01_time = ct01_times[0] if ct01_times else None

        for diff in DIFFS:
            d1 = decompress_auto(r1.files[f"data/seq/{s_tag}_{diff}.seq_"])
            d2 = decompress_auto(r2.files[f"data/seq/{o2_slot}_{diff}.seq_"])
            skip_target = (
                ct01_time
                if ct01_time is not None
                else (struct.unpack_from("<I", parse_seq(d1).sec2_raw, 12)[0] - 194)
            )
            conv = convert_seq_v9_to_v13(d1, d2, f"{o2_slot}.oml", intro_skip_target=skip_target)
            r2.files[f"data/seq/{o2_slot}_{diff}.seq_"] = lz77_compress(conv)
            seq_count += 1
            if diff == "n" and st in (1, 4):
                demo_key = "data/seq/demo00.seq_" if st == 1 else "data/seq/demo01.seq_"
                r2.files[demo_key] = lz77_compress(extract_demo_seq_v13(conv))

        # 1b. Stage comic timeline (.oml_)
        s_oml = convert_stage_oml_v1_to_v3(o1_oml_dec)
        r2.files[f"data/seq/{o2_slot}.oml_"] = lz77_compress(s_oml)
        oml_count += 1

        # 1c. BGM metadata
        r2.files[f"data/bgm/{o2_slot}"] = r1.files[f"data/bgm/{s_tag}"]
        if st == 15:
            r2.files["data/bgm/OS15"] = r1.files[f"data/bgm/{s_tag}"]

        # 1d. Stage movies (.omv_) and 2D panels (remove stale O2 stage files except those referenced by OS15B/OSB*)
        mov_pref = f"data/mov/{s_tag}/"
        mv2d_pref = f"data/2d/mv/{s_tag}/"
        for existing in [k for k in r2.files if k.startswith((mov_pref, mv2d_pref)) and k not in keep_o2]:
            del r2.files[existing]

        for k, data in r1.files.items():
            if k.startswith(mov_pref):
                if k == "data/mov/s02/ct06_1.omv_":
                    # Unused v5 leftover referencing missing mv/cm/ct05
                    continue
                conv_omv = convert_o1_omv(data, mbr_sentinel=0)
                if k in ending_sp_omvs:
                    dec_sp = decompress_auto(conv_omv)
                    if k in sp04_omvs:
                        dec_sp_buf = bytearray(dec_sp)
                        cur_fr = struct.unpack_from("<I", dec_sp_buf, 4)[0]
                        if k == "data/mov/s15/SP_04n.omv_":
                            assert cur_fr == 165, f"{k} expected frames==165, got {cur_fr}"
                        else:
                            assert cur_fr in (165, 210), f"{k} unexpected frames={cur_fr}"
                        if cur_fr != 210:
                            struct.pack_into("<I", dec_sp_buf, 4, 210)
                            dec_sp = bytes(dec_sp_buf)
                            if k == "data/mov/s15/SP_04n.omv_":
                                dec_sp = fix_sp04n_bg2_tracks(dec_sp)
                    if k in ENDING_SBR_PATCHES:
                        sbr_ents, clear_sbld = ENDING_SBR_PATCHES[k]
                        dec_sp = patch_omv_sbr_track(dec_sp, sbr_ents)
                        if clear_sbld:
                            dec_sp = clear_omv_sbld_track(dec_sp)
                    assert_ending_omv_invariants(dec_sp, k)
                    conv_omv = lz77_compress(dec_sp)
                elif k in plc01_omvs:
                    staggered = stagger_plc01_sub_bg_tracks(decompress_auto(conv_omv), plc01_omvs[k])
                    conv_omv = lz77_compress(staggered)
                r2.files[k] = conv_omv
                omv_count += 1
            elif k.startswith(mv2d_pref) and not k.endswith(".lnk"):
                r2.files[k] = data
                omv_count += 1

        if st == 3:
            for pk, variant in plc01_omvs.items():
                stats = measure_omv_sub_bg_load(decompress_auto(r2.files[pk]), r2.files)
                assert stats["peak_loop_bytes"] <= 25000, f"{pk} peak {stats['peak_loop_bytes']} B > 25000 B"
                assert stats["peak_loop_layers"] <= 1, f"{pk} simultaneous Sub BG layers {stats['peak_loop_layers']} > 1"
                assert stats["peak_loop_files"] <= 2, f"{pk} peak files/frame {stats['peak_loop_files']} > 2"
                assert stats["avg_kbs"] < 550.0, f"{pk} avg load {stats['avg_kbs']:.1f} KB/s >= 550 KB/s"

        # 1e. Intro OML
        o1_intro_key = f"data/mov/intro/{s_tag}.oml_" if st < 15 else "data/mov/intro/s15_n.oml_"
        o2_intro_ver = parse_oml(decompress_auto(r2.files[f"data/mov/intro/{o2_slot}.oml_"])).version
        intro_dec = convert_aux_oml(decompress_auto(r1.files[o1_intro_key]), o2_intro_ver)
        if st == 15:
            intro_parsed = parse_oml(intro_dec)
            assert intro_parsed.movies[5] == "s15/OP_06"
            intro_parsed.movies[5] = "s15/OP_06!"
            intro_dec = serialize_oml(intro_parsed)
            for diff, src_suf in (("e", "_1"), ("n", ""), ("h", "_2"), ("x", "_3")):
                r2.files[f"data/mov/s15/OP_06{diff}.omv_"] = r2.files[f"data/mov/s15/OP_06{src_suf}.omv_"]
        intro_conv = lz77_compress(intro_dec)
        r2.files[f"data/mov/intro/{o2_slot}.oml_"] = intro_conv
        if st == 15:
            r2.files["data/mov/intro/OS15.oml_"] = intro_conv
        oml_count += 1

        # 1f. Game Over OML
        o1_govr_key = f"data/mov/govr/{s_tag}.oml_" if st < 15 else "data/mov/govr/s15_n.oml_"
        o2_govr_ver = parse_oml(decompress_auto(r2.files[f"data/mov/govr/{o2_slot}.oml_"])).version
        govr_dec = convert_aux_oml(decompress_auto(r1.files[o1_govr_key]), o2_govr_ver)
        if st == 15:
            govr_parsed = parse_oml(govr_dec)
            assert (govr_parsed.movies[1], govr_parsed.movies[2], govr_parsed.movies[4]) == (
                "s15/OV_02",
                "s15/OV_03",
                "s15/OV_05_a",
            )
            govr_parsed.movies[1] = "s15/OV_02!"
            govr_parsed.movies[2] = "s15/OV_03!"
            govr_parsed.movies[4] = "s15/OV_05!"
            govr_dec = serialize_oml(govr_parsed)
            for base, n_suf in (("OV_02", ""), ("OV_03", ""), ("OV_05", "_a")):
                for diff, src_suf in (("e", "_1"), ("n", n_suf), ("h", "_2"), ("x", "_3")):
                    r2.files[f"data/mov/s15/{base}{diff}.omv_"] = r2.files[f"data/mov/s15/{base}{src_suf}.omv_"]
        govr_conv = lz77_compress(govr_dec)
        r2.files[f"data/mov/govr/{o2_slot}.oml_"] = govr_conv
        oml_count += 1

        # 1g. Clear OMLs (normal, BD, SG variants), remapped to SDAT slot 47 (O1 CLRCM_SE)
        for diff in DIFFS:
            o1_clr = decompress_auto(r1.files[f"data/mov/clr/{s_tag}_{diff}.oml_"])
            for suf in ("", "BD", "SG"):
                key = f"data/mov/clr/{clr_slot}_{diff}{suf}.oml_"
                tver = parse_oml(decompress_auto(r2.files[key])).version
                c_conv = lz77_compress(convert_aux_oml(o1_clr, tver, seqarc_override=47, bank_override=47))
                r2.files[key] = c_conv
                if st == 15:
                    r2.files[f"data/mov/clr/OS15A_{diff}{suf}.oml_"] = c_conv
                oml_count += 1

        # 1h. Preview OMV (single + multiplayer/ghost) & 2D assets
        prev_omv = r1.files[f"data/mov/preview/{s_tag}.omv_"]
        om_slot = f"OM{st:02d}" if st < 15 else "OM15A"
        r2.files[f"data/mov/preview/{om_slot}.omv_"] = prev_omv
        r2.files[f"data/mov/preview/{om_slot}G.omv_"] = prev_omv
        o1_prev_ncgr = r1.files[f"data/2d/mv/preview/{s_tag}/bg0_s.NCGR_"]
        o1_prev_nclr = r1.files[f"data/2d/mv/preview/{s_tag}/bg_s.NCLR_"]
        o1_prev_nscr = r1.files[f"data/2d/mv/preview/{s_tag}/bg0_s.NSCR_"]
        for diff in DIFFS:
            r2.files[f"data/mov/preview/{o2_slot}_{diff}.omv_"] = prev_omv
            r2.files[f"data/2d/mv/preview/{o2_slot}_{diff}.NCGR_"] = o1_prev_ncgr
            r2.files[f"data/2d/mv/preview/{o2_slot}_{diff}.NCLR_"] = o1_prev_nclr
            r2.files[f"data/2d/mv/preview/{o2_slot}_{diff}.NSCR_"] = o1_prev_nscr
            if st == 15:
                r2.files[f"data/mov/preview/OS15_{diff}.omv_"] = prev_omv
        prev_2d_pref = f"data/2d/mv/preview/{s_tag}/"
        for k, data in r1.files.items():
            if k.startswith(prev_2d_pref):
                r2.files[k] = data

        # 1i. Result screen portraits (hk/OS01..OS15A)
        hk_cg, hk_cl, hk_sc = convert_o1_hk_to_o2_hk(
            r1.files[f"data/2d/hk/{s_tag}.NCGR_"],
            r1.files[f"data/2d/hk/{s_tag}.NCLR_"],
            r1.files[f"data/2d/hk/{s_tag}.NCER_"],
            r2.files[f"data/2d/hk/{o2_slot}.NCGR_"],
            r2.files[f"data/2d/hk/{o2_slot}.NCLR_"],
            r2.files[f"data/2d/hk/{o2_slot}.NSCR_"],
        )
        r2.files[f"data/2d/hk/{o2_slot}.NCGR_"] = hk_cg
        r2.files[f"data/2d/hk/{o2_slot}.NCLR_"] = hk_cl
        r2.files[f"data/2d/hk/{o2_slot}.NSCR_"] = hk_sc

        # 1j. Result screen thumbnails (hk/thumb/OS01..OS15A & OM01..OM15A; marubatu preserved)
        m_tag = f"m{st:02d}"
        for ext in ("ntft_", "ntfp_"):
            src_s = f"data/3d/hk/thumb/{s_tag}.{ext}"
            r2.files[f"data/3d/hk/thumb/{o2_slot}.{ext}"] = lz77_compress(decompress_auto(r1.files[src_s]))
            dst_om = f"data/3d/hk/thumb/{om_slot}.{ext}"
            if dst_om in r2.files:
                src_m = f"data/3d/hk/thumb/{m_tag}.{ext}"
                src_key = src_m if src_m in r1.files else src_s
                r2.files[dst_om] = lz77_compress(decompress_auto(r1.files[src_key]))

    # 2. Shared O1 comic/2D assets & cross-stage relocated 2D dirs (copied AFTER stage cleanup)
    shared_copied = 0
    for k, data in r1.files.items():
        if k.startswith(("data/mov/cmn/", "data/2d/mv/cm/")):
            r2.files[k] = convert_o1_omv(data, mbr_sentinel=0) if k.endswith(".omv_") else data
            if k.startswith("data/mov/cmn/ct01") and k.endswith(".omv_"):
                cdec = decompress_auto(r2.files[k])
                cpos = 8
                for _ in range(2):
                    cpos += 5 + struct.unpack_from("<I", cdec, cpos + 1)[0] * 8
                ccnt2 = struct.unpack_from("<I", cdec, cpos + 1)[0]
                if ccnt2 == 1:
                    cfr, cval = struct.unpack_from("<Ii", cdec, cpos + 5)
                    assert not (cfr == 0 and cval == -16), f"Safety violation: {k} MBr must stay 0, got {cval}"
            shared_copied += 1
        elif k.startswith(NON_COLLIDING_EXTRA_2D_PREFIXES) and not k.endswith(".lnk"):
            r2.files[k] = data
            shared_copied += 1

    # Relocate the two colliding cross-stage 2D subdirs into s04/ and s13/
    for old_rel, new_rel in RELOCATE_2D_PATHS.items():
        old_pref = f"data/2d/{old_rel}/"
        new_pref = f"data/2d/{new_rel}/"
        for k, data in r1.files.items():
            if k.startswith(old_pref) and not k.endswith(".lnk"):
                r2.files[new_pref + k[len(old_pref) :]] = data
                shared_copied += 1

    # Ensure any cross-stage 2D refs inside ported OMVs (needed for partial builds like --stages 1) are copied
    o1_2d_lower: dict[str, list[str]] = {}
    for k in r1.files:
        if k.startswith("data/2d/mv/") and not k.endswith(".lnk"):
            parent = k.rsplit("/", 1)[0].lower()
            o1_2d_lower.setdefault(parent, []).append(k)
    r2_lower = {k.lower() for k in r2.files}
    for st in stages:
        s_tag = f"s{st:02d}"
        for k, omv_blob in list(r2.files.items()):
            if k.startswith(f"data/mov/{s_tag}/") and k.endswith(".omv_"):
                omv_dec = decompress_auto(omv_blob)
                for m in re.finditer(rb"(mv/(?:(?!mv/)[a-zA-Z0-9_/-])+)\x00", omv_dec):
                    p2d = "data/2d/" + m.group(1).decode("ascii")
                    parent_low = p2d.rsplit("/", 1)[0].lower()
                    if not any(rk.startswith(p2d.lower()) for rk in r2_lower):
                        for src_k in o1_2d_lower.get(parent_low, []):
                            r2.files[src_k] = r1.files[src_k]
                            r2_lower.add(src_k.lower())
                            shared_copied += 1

    # 2b. Patch Menu Song Title Atlases & High Score Character Icons
    print("Patching song title & character UI atlases...")
    o1_glyphs = extract_o1_song_titles(
        r1.files["data/3d/menu/songtitle.ntft_"],
        r1.files["data/3d/menu/songtitle.ntfp_"],
    )
    slot_map_1 = {st - 1: st for st in stages if 1 <= st <= 10}
    slot_map_2 = {st - 11: st for st in stages if 11 <= st <= 15}
    for base, smap, red_only in (
        ("data/3d/menu/mvs_song1", slot_map_1, False),
        ("data/3d/menu/mvs_song2", slot_map_2, False),
        ("data/3d/menu/mcoop_song1", slot_map_1, True),
        ("data/3d/menu/mcoop_song2", slot_map_2, True),
    ):
        if smap:
            r2.files[f"{base}.ntft_"] = patch_mvs_mcoop_song_atlas(
                r2.files[f"{base}.ntft_"],
                r2.files[f"{base}.ntfp_"],
                o1_glyphs,
                smap,
                single_red_only=red_only,
            )
    r2.files["data/3d/menu/replay_mgr1.ntft_"] = patch_replay_mgr1(
        r2.files["data/3d/menu/replay_mgr1.ntft_"],
        r2.files["data/3d/menu/replay_mgr1.ntfp_"],
        o1_glyphs,
        stages,
    )
    r1_hk_assets = {
        st: (
            r1.files[f"data/2d/hk/s{st:02d}.NCGR_"],
            r1.files[f"data/2d/hk/s{st:02d}.NCLR_"],
            r1.files[f"data/2d/hk/s{st:02d}.NCER_"],
        )
        for st in stages
    }
    r2.files["data/3d/menu/hiscr_char.ntft_"] = patch_hiscr_char(
        r2.files["data/3d/menu/hiscr_char.ntft_"],
        r2.files["data/3d/menu/hiscr_char.ntfp_"],
        r1_hk_assets,
    )

    # 2c. Boot logo (misc/logo) & Title screen (data/mov/misc/title.omv_, data/2d/mv/title/*, data/bgm/title) + OV1 patches
    print("Porting boot logo, title screen & block 0..6 cutscenes...")
    for stale in [k for k in r2.files if k.startswith("data/2d/mv/misc/logo/")]:
        del r2.files[stale]
    logo_2d_copied = 0
    for k, data in r1.files.items():
        if k.startswith("data/2d/mv/misc/logo/") and not k.endswith(".lnk"):
            r2.files[k] = data
            logo_2d_copied += 1
    assert logo_2d_copied == 5, f"Expected 5 O1 misc/logo 2D files, got {logo_2d_copied}"
    logo_omv = convert_o1_omv(r1.files["data/mov/misc/logo.omv_"])
    assert struct.unpack_from("<I", decompress_auto(logo_omv), 4)[0] == 240, "O1 logo.omv_ expected 240 frames"
    r2.files["data/mov/misc/logo.omv_"] = logo_omv

    for stale in [k for k in r2.files if k.startswith("data/2d/mv/misc/title/")]:
        del r2.files[stale]
    r2.files["data/mov/misc/title.omv_"] = convert_o1_omv(r1.files["data/mov/misc/title.omv_"])
    r2.files["data/bgm/title"] = r1.files["data/bgm/title"]
    for k, data in r1.files.items():
        if k.startswith("data/2d/mv/title/") and not k.endswith(".lnk"):
            r2.files[k] = data

    # Patch OV1:
    # (1) 0x020A84A8 POWCNT1 bit 15 = 1 (Main=TOP, Sub=BOTTOM)
    # (2) 0x020A8610 start title BGM at frame 121
    # (3) 0x020ABD94 bypass 3Dmap_last (OS15A/OS15B split map) so OS15A launches directly
    ov1 = r2.arm9_overlays[1]
    ov1_dec = bytearray(blz_decompress(ov1.data))
    assert len(ov1_dec) == ov1.ram_size == 0x60E0, f"Unexpected OV1 size: 0x{len(ov1_dec):X}"
    assert struct.unpack_from("<I", ov1_dec, 0x0408)[0] == 0xE3C30902
    assert struct.unpack_from("<I", ov1_dec, 0x0570)[0] == 0xE3500000
    assert struct.unpack_from("<I", ov1_dec, 0x3CF4)[0] == 0x1A000021
    struct.pack_into("<I", ov1_dec, 0x0408, 0xE3830902)
    struct.pack_into("<I", ov1_dec, 0x0570, 0xE3500078)
    struct.pack_into("<I", ov1_dec, 0x3CF4, 0xEA000021)

    # Track B: main menu 3D (OV1 0x020AA20C) — O1 layout, uniform 0.60 scale, CHRTMGUEST disabled.
    # ARM9 0x0208FE08..4C scale table is shared with in-game 3D (ARM9 0x02067484) -> left untouched;
    # the menu-only load at 0x020AA344 instead reads 0x999 from the CHRTMGUEST block (dead after 0x020AA384).
    for off, orig_w, new_w in (
        (0x1B94, 0x1A000015, 0x1A00003A),  # 0x020A9C34 bne 0x020A9C90 -> bne 0x020A9D24 (skip 100-tick force restart)
        (0x1F54, 0x00000A3D, 0x00001000),  # 0x020A9FF4 main menu 3D anim speed 0.64x -> 1.0x
        (0x21A0, 0xE3A09A25, 0xE3A09A19),  # 0x020AA240 mov r9, #0x25000 -> #0x19000 (side X = +25)
        (0x21C8, 0xE2451803, 0xE2451A16),  # 0x020AA268 sub r1, r5, #0x30000 -> #0x16000 (Y = -22)
        (0x21E0, 0xE2453A25, 0xE2453A19),  # 0x020AA280 sub r3, r5, #0x25000 -> #0x19000 (side X = -25)
        (0x22A4, 0xE4960014, 0xE59F003C),  # 0x020AA344 ldr r0, [r6], #20 -> ldr r0, [pc, #0x3C] (=0x020AA388)
        (0x22E4, 0xBA000019, 0xEA000019),  # 0x020AA384 blt 0x020AA3F0 -> b 0x020AA3F0 (CHRTMGUEST off)
        (0x22E8, 0xE59F0090, 0x00000999),  # 0x020AA388 (unreachable) -> literal 0x999 (scale 0.60)
    ):
        assert off not in (0x0408, 0x0570, 0x3CF4)
        assert struct.unpack_from("<I", ov1_dec, off)[0] == orig_w, f"OV1 0x{off:X} unexpected bytes"
        struct.pack_into("<I", ov1_dec, off, new_w)

    # Track C #4: rank-up notice screen score coordinates (OV1 0x020A8CBC / 0x020A8CC0)
    for off, orig_w, new_w in TRACK_C_OV1_PATCHES:
        assert off not in (0x0408, 0x0570, 0x3CF4, 0x1B94, 0x1F54, 0x21A0, 0x21C8, 0x21E0, 0x22A4, 0x22E4, 0x22E8)
        assert struct.unpack_from("<I", ov1_dec, off)[0] == orig_w, f"OV1 0x{off:X} unexpected bytes"
        struct.pack_into("<I", ov1_dec, off, new_w)

    # Track E: O1 12-rank max cap 12 -> 11 in OV1 (non-overlapping with Track C #4)
    for off, orig_w, new_w in TRACK_E_OV1_PATCHES:
        assert off not in (0x0408, 0x0570, 0x3CF4, 0x0C1C, 0x0C20)
        assert struct.unpack_from("<I", ov1_dec, off)[0] == orig_w, f"OV1 0x{off:X} unexpected bytes"
        struct.pack_into("<I", ov1_dec, off, new_w)
    ov1.data = bytes(ov1_dec)
    ov1.flags = 0

    # 2d. Stage unlock / chapter cutscenes (block/0..6) & O1 Ending (block/7 + endroll0/1 + bgm/ending)
    for stale in [
        k
        for k in r2.files
        if k.startswith(("data/mov/block/b00_", "data/2d/mv/block/b_0", "data/2d/mv/misc/endroll/"))
        or k == "data/mov/misc/endroll.omv_"
    ]:
        del r2.files[stale]
    for blk in range(7):
        for diff in DIFFS:
            key = f"data/mov/block/{blk}_{diff}.oml_"
            tver = parse_oml(decompress_auto(r2.files[key])).version
            r2.files[key] = lz77_compress(convert_aux_oml(decompress_auto(r1.files[key]), tver))
            oml_count += 1
    o1_end_oml = decompress_auto(r1.files["data/mov/misc/end.oml_"])
    for diff in DIFFS:
        key = f"data/mov/block/7_{diff}.oml_"
        tver = parse_oml(decompress_auto(r2.files[key])).version
        r2.files[key] = lz77_compress(convert_aux_oml(o1_end_oml, tver))
        oml_count += 1
    for er_name in ("data/mov/misc/endroll0.oml_", "data/mov/misc/endroll1.oml_"):
        er_oml = parse_oml(convert_aux_oml(decompress_auto(r1.files[er_name]), 1))
        assert er_oml.events[-1][0] == 11215 and er_oml.events[-1][1] == 0xFFFF, (
            f"{er_name} unexpected end event: {er_oml.events[-1]}"
        )
        er_oml.events[-1] = (11220,) + er_oml.events[-1][1:]
        r2.files[er_name] = lz77_compress(serialize_oml(er_oml))
        oml_count += 1
    r2.files["data/bgm/ending"] = r1.files["data/bgm/ending"]
    for k, data in r1.files.items():
        if k.startswith(("data/mov/block/b0", "data/mov/misc/end/")):
            r2.files[k] = convert_o1_omv(data) if k.endswith(".omv_") else data
            omv_count += 1
        elif k.startswith(("data/2d/mv/block/b0", "data/2d/mv/end/")) and not k.endswith(".lnk"):
            r2.files[k] = data
            omv_count += 1

    # 2d-2. Rank-up cutscenes (LV_00..11) & Gallery MAX-rank CG (O1 LV_01..11)
    for k, data in r1.files.items():
        if k.startswith("data/2d/mv/rnk/LV_01/") and not k.endswith(".lnk"):
            r2.files[k] = data
            omv_count += 1
    r2.files["data/mov/rnk/LV_00.omv_"] = convert_o1_omv(r1.files["data/mov/rnk/LV_01.omv_"])
    omv_count += 1
    for rnk_i in range(1, 12):
        rnk_key = f"data/mov/rnk/LV_{rnk_i:02d}.omv_"
        r2.files[rnk_key] = convert_o1_omv(r1.files[rnk_key])
        omv_count += 1
    for dst_name, src_name in (
        ("bg9_m.NCGR_", "bg2_m.NCGR_"),
        ("bg9_m.NSCR_", "bg2_m.NSCR_"),
        ("bg_me.NCLR_", "bg_m.NCLR_"),
        ("bg9_s.NCGR_", "bg0_s.NCGR_"),
        ("bg9_s.NSCR_", "bg0_s.NSCR_"),
        ("bg9-1_s.NCGR_", "bg1_s.NCGR_"),
        ("bg9-1_s.NSCR_", "bg1_s.NSCR_"),
        ("bg_se.NCLR_", "bg_s.NCLR_"),
    ):
        r2.files[f"data/2d/mv/rnk/LV_00/{dst_name}"] = r1.files[f"data/2d/mv/rnk/LV_01/{src_name}"]

    # 2e. Tutorial (data/mov/s00/*, data/2d/mv/s00/*, TUT_t.oml_) + full CHRGCHR*9 + HR1_01 palette remap + OV0/ARM9 patches
    print("Porting O1 tutorial & patching OV0/ARM9...")
    for stale in [k for k in r2.files if k.startswith(("data/mov/s00/", "data/2d/mv/s00/")) and k not in keep_o2]:
        del r2.files[stale]
    for k, data in r1.files.items():
        if k.startswith("data/mov/s00/") and k.endswith(".omv_"):
            conv = convert_o1_omv(data)
            if k == "data/mov/s00/KI_01.omv_":
                conv = fix_ki01_subbg0_overflow(conv)
            r2.files[k] = conv
            omv_count += 1
        elif k.startswith("data/2d/mv/s00/") and not k.endswith(".lnk"):
            r2.files[k] = data
            omv_count += 1
    hr1_nclr, hr1_ncer = remap_obj_palettes(
        r2.files["data/2d/mv/s00/HR1_01/obj_s.NCLR_"],
        r2.files["data/2d/mv/s00/HR1_01/obj_s.NCER_"],
        {11: 10, 12: 10, 13: 11, 14: 7, 15: 8},
    )
    r2.files["data/2d/mv/s00/HR1_01/obj_s.NCLR_"] = hr1_nclr
    r2.files["data/2d/mv/s00/HR1_01/obj_s.NCER_"] = hr1_ncer

    skip_nclr, skip_ncer = remap_obj_palettes(
        r2.files["data/2d/if/skipbtn.NCLR_"],
        r2.files["data/2d/if/skipbtn.NCER_"],
        {8: 13},
    )
    r2.files["data/2d/if/skipbtn.NCLR_"] = skip_nclr
    r2.files["data/2d/if/skipbtn.NCER_"] = skip_ncer

    # O1 3D character models (6 NSBMD) & repacked animations (16 + 2 CHRGCHR*9 NSBCA)
    n_mdl, n_bca = patch_o1_character_models_and_anims(r1.files, r2.files)
    print(f"Ported O1 3D characters: {n_mdl} NSBMD models, {n_bca} NSBCA animation archives")

    for base_id in ("00", "03", "10", "13"):
        r2.files[f"data/3d/mdl/CHRGCHR{base_id}9.nsbca_"] = r2.files[f"data/3d/mdl/CHRGCHR{base_id}0.nsbca_"]

    # Spinner disc texture & palette (O1)
    r2.files["data/3d/roll_base.ntft_"] = r1.files["data/3d/roll_base.ntft_"]
    r2.files["data/3d/roll_base.ntfp_"] = r1.files["data/3d/roll_base.ntfp_"]

    # Result screen kiai graph frame (O1 J == O2 J layout & palette)
    r2.files["data/3d/hk/graph_t_221_105.ntft_"] = r1.files["data/3d/hk/graph_t_221_105.ntft_"]

    # Result screen stamp (O1 256x128 2bpp -> O2 512x128 2bpp, JP/KR shared)
    patch_o1_hk_stamp(r1.files, r2.files)

    # Result screen backgrounds, result.NCLR_, num, and rank (O1 spec, JP/KR shared)
    patch_o1_hk_top_and_bg(r1.files, r2.files)

    # Stage select top-screen background (Sub BG3) & per-difficulty character layer (Sub BG2)
    patch_o1_stgsel_top_bg(r1.files, r2.files)

    # Track B: main menu top (top_bg_t1/t1clr + top_bg_t.NCLR_) & bottom (top_bg_b) BGs, O1 8bpp -> 4bpp
    mm_bg = patch_o1_main_menu_bg(r1.files, r2.files)
    print("Patched main menu BGs (4bpp): " + ", ".join(
        f"{k}={v['num_tiles']} tiles/{v['tile_dsize']} B remap={v['remapped']}" for k, v in mm_bg.items()
    ))
    patch_o1_lvsel_and_menu_fg(r1.files, r2.files)
    # Main menu stairs TOPBG2: expand height/UV 48.0 -> 64.0 (+0x11EE) & center Y 360.0 -> 352.0 (+0x114D) for y=128..191
    top_gui = bytearray(r2.files["data/menu/top_menu.gui"])
    assert len(top_gui) == 4856, f"top_menu.gui unexpected length: {len(top_gui)}"
    assert top_gui[0x114D:0x1151] == b"\x00\x80\x16\x00", (
        f"top_menu.gui +0x114D unexpected bytes: {top_gui[0x114D:0x1151].hex()}"
    )
    assert top_gui[0x11EE:0x11F2] == b"\x00\x00\x03\x00", (
        f"top_menu.gui +0x11EE unexpected bytes: {top_gui[0x11EE:0x11F2].hex()}"
    )
    top_gui[0x114D:0x1151] = b"\x00\x00\x16\x00"
    top_gui[0x11EE:0x11F2] = b"\x00\x00\x04\x00"
    r2.files["data/menu/top_menu.gui"] = bytes(top_gui)
    print("Patched Track B extra assets: top_menu.gui TOPBG2 Y=352.0 H=64.0, top_bg_t2 dote, lvsel_bg_t/b, lvsel_bg_obi & 2d lvsel_chr clear, lvsel_bg_t2 rock, 3d lvsel_chr00..03")

    # Track C #7 (re-scoped): keep option_menu.gui BTN_GALLERY intact; hide only gallery_top.gui BTN_SUPER
    gal_gui = bytearray(r2.files["data/menu/gallery_top.gui"])
    assert len(gal_gui) == 3966, f"gallery_top.gui unexpected length: {len(gal_gui)}"
    assert gal_gui[0x059F:0x05A7] == b"GUI_CTRL", "gallery_top.gui BTN_SUPER GUI_CTRL @0x059F missing"
    assert gal_gui[0x05BF:0x05C8] == b"BTN_SUPER", "gallery_top.gui BTN_SUPER name @0x05BF missing"
    for off, orig_b, new_b in GALLERY_TOP_GUI_PATCHES:
        assert gal_gui[off : off + len(orig_b)] == orig_b, (
            f"gallery_top.gui +0x{off:X} unexpected bytes: {gal_gui[off:off + len(orig_b)].hex()}"
        )
        gal_gui[off : off + len(new_b)] = new_b
    r2.files["data/menu/gallery_top.gui"] = bytes(gal_gui)

    # Track C #9: remove duplicated bottom '難易度を 選ぶべし' label (lvsel_btn.NCER_ Cell 22 num_oam 15 -> 0)
    r2.files["data/2d/menu/lvsel_btn.NCER_"] = hide_lvsel_btn_duplicate_label(r2.files["data/2d/menu/lvsel_btn.NCER_"])

    # Track C #2: 'saving...' BGs <- O1 loading (black 1:1, white with inverted palette 1..15; JP/KR auto)
    patch_o1_saving_bg(r1.files, r2.files)

    # Track C #6: replay icons (replay_mgr2 song_idx 0..14) <- O1 hk/s01..s15 faces (x>=27 & ntfp_ kept O2)
    r2.files["data/3d/menu/replay_mgr2.ntft_"] = patch_replay_mgr2_icons(
        r2.files["data/3d/menu/replay_mgr2.ntft_"],
        r2.files["data/3d/menu/replay_mgr2.ntfp_"],
        r1_hk_assets,
    )
    print("Patched Track C assets: gallery_top.gui BTN_SUPER hidden, lvsel_btn Cell22=0, saving/saving_w <- O1 loading, replay_mgr2 icons 0..14")

    # O1 in-game 3D note, combo, and judgment textures (JP/KR shared)
    patched_gp = patch_o1_gameplay_textures(r1.files, r2.files)
    print(f"Patched O1 gameplay 3D textures: {', '.join(patched_gp)}")

    # O1 number fonts: if/score_num + glow.NCLR_ sync, 3D scorenum, stgsel_stginfo (JP/KR shared)
    patched_nf = patch_o1_number_fonts(r1.files, r2.files)
    print(f"Patched O1 number fonts: {', '.join(patched_nf)}")

    # Track E: Main menu top_rank + Rank screen top 13 BGs, bottom BGs, and large plates (JP/KR auto)
    rank_top_stats = patch_o1_rank_screen(r1.files, r2.files)
    max_t_tiles = max(s["num_tiles"] for s in rank_top_stats.values())
    max_t_banks = max(s["num_banks"] for s in rank_top_stats.values())
    print(
        f"Patched Track E rank assets: top_rank, rank_plate01..02, "
        f"rank_bg_t1..13 (max {max_t_tiles} tiles, {max_t_banks} banks), rank_bg_b1..2"
    )

    # #10A: Clear chromakey backdrop pal[0] (0x03E0/0x001F -> 0x0000) in stage/misc data/2d/mv/**/bg_m.NCLR_
    # Exclude data/2d/mv/title/bg_m.NCLR_: its pal[0]=0x001F is the title screen lower red backdrop, not chromakey.
    cleared_bg_m = 0
    for nclr_k in sorted(r2.files):
        if (
            nclr_k.startswith("data/2d/mv/")
            and nclr_k.endswith("/bg_m.NCLR_")
            and nclr_k != "data/2d/mv/title/bg_m.NCLR_"
        ):
            ndec = bytearray(decompress_auto(r2.files[nclr_k]))
            ttlp = ndec.find(b"TTLP")
            if ttlp != -1 and struct.unpack_from("<H", ndec, ttlp + 24)[0] in (0x03E0, 0x001F):
                struct.pack_into("<H", ndec, ttlp + 24, 0x0000)
                r2.files[nclr_k] = lz77_compress(bytes(ndec))
                cleared_bg_m += 1
    print(f"Cleared chromakey pal[0] -> 0x0000 in {cleared_bg_m} bg_m.NCLR_ files")

    # Normalize slot 13 of all 48 data/2d/mv/**/obj_m.NCLR_ to skipbtn palette (2D skipbtn protection)
    norm_obj_m = normalize_obj_m_skipbtn_slot(r2.files)
    print(f"Normalized slot 13 in {norm_obj_m} obj_m.NCLR_ files")

    # Localized 3D/2D HUD textures (osu_text, achieve, kiai_graph, text_mawase, touch_s, skipbtn) — skipped for JP O1
    patched_hud = patch_localized_3d_hud(r1.files, r2.files)
    if patched_hud:
        print(f"Patched localized 3D HUD textures: {', '.join(patched_hud)}")

    tut_oml = convert_stage_oml_v1_to_v3(decompress_auto(r1.files["data/seq/s00.oml_"]))
    r2.files["data/seq/TUT_t.oml_"] = lz77_compress(tut_oml)
    oml_count += 1

    # Patch ARM9:
    # (1) Sub-OBJ obj_s.NCLR_ upload size 0x100 -> 0x1A0 (13 pals 0..12; protects slot 13 skipbtn + 14..15 glow/score_num)
    # (2) Remove Asahi Ouendan: table_1FCC all 0s & disable OS15A dual-squad/chaining (0x91FAC = "NONE")
    # (3) Reorder stage tables (0x92020, 0x920C0, 0x92160) sequentially to OS01..OS15A
    # (4) Fix O1 chapter/block unlock progression (0x8FB4C, 0x8FB9C, 0x9020C)
    # (5) Make OS15A (idx 14) final boss for clear checks & direct ending (0x56F00, 0x7DFE4..0x7DFEC)
    # (6) Bypass GetPlayableStgBlock bonus loop (0x576E8) & disable O2 bonus stage unlocks (0x7E0F4..0x7E0F8)
    arm9_dec = bytearray(blz_decompress(r2.arm9))
    assert len(arm9_dec) == 0x949D8, f"Unexpected ARM9 size: 0x{len(arm9_dec):X}"
    assert struct.unpack_from("<II", arm9_dec, 0x0B80) == (0xDEC00621, 0x2106C0DE)
    assert struct.unpack_from("<I", arm9_dec, 0x0B78)[0] == 0x020586D0
    struct.pack_into("<I", arm9_dec, 0x0B78, 0)
    assert struct.unpack_from("<I", arm9_dec, 0x667BC)[0] == 0xE3A01C01
    struct.pack_into("<I", arm9_dec, 0x667BC, 0xE3A01F68)

    assert struct.unpack_from("<19I", arm9_dec, 0x91FCC) == (
        0, 1, 0, 1, 0, 0, 1, 0, 1, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1
    )
    struct.pack_into("<19I", arm9_dec, 0x91FCC, *([0] * 19))
    assert arm9_dec[0x91FAC : 0x91FB4] == b"OS15A\x00\x00\x00"
    arm9_dec[0x91FAC : 0x91FB4] = b"NONE\x00\x00\x00\x00"

    orig_os = ["OS01","OS02","OS04","OS06","OS08","OS10","OSB02","OS11","OS03","OS07","OS14","OS12","OS13","OS05","OS15A","OS15B","OSB03","OSB01","OS09"]
    seq_os  = ["OS01","OS02","OS03","OS04","OS05","OS06","OS07","OS08","OS09","OS10","OS11","OS12","OS13","OS14","OS15A","OS15B","OSB03","OSB01","OSB02"]
    orig_om = ["OM" + s[2:] for s in orig_os]
    seq_om  = ["OM" + s[2:] for s in seq_os]
    for tbl_off in (0x92020, 0x920C0):
        assert arm9_dec[tbl_off : tbl_off + 152] == b"".join(s.encode("ascii").ljust(8, b"\x00") for s in orig_os)
        arm9_dec[tbl_off : tbl_off + 152] = b"".join(s.encode("ascii").ljust(8, b"\x00") for s in seq_os)
    assert arm9_dec[0x92160 : 0x92160 + 152] == b"".join(s.encode("ascii").ljust(8, b"\x00") for s in orig_om)
    arm9_dec[0x92160 : 0x92160 + 152] = b"".join(s.encode("ascii").ljust(8, b"\x00") for s in seq_om)

    assert struct.unpack_from("<20I", arm9_dec, 0x8FB4C) == (0, 1, 1, 1, 2, 2, 2, 3, 3, 3, 3, 4, 5, 5, 6, 7, 2, 3, 5, 7)
    struct.pack_into("<20I", arm9_dec, 0x8FB4C, 0, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 4, 5, 5, 6, 7, 2, 3, 5, 7)
    assert struct.unpack_from("<8I", arm9_dec, 0x8FB9C) == (1, 4, 7, 11, 12, 14, 15, 0)
    struct.pack_into("<8I", arm9_dec, 0x8FB9C, 1, 4, 8, 11, 12, 14, 15, 0)
    assert struct.unpack_from("<I", arm9_dec, 0x9020C)[0] == 16
    struct.pack_into("<I", arm9_dec, 0x9020C, 15)

    assert struct.unpack_from("<I", arm9_dec, 0x56F00)[0] == 0xE280000E
    struct.pack_into("<I", arm9_dec, 0x56F00, 0xE3A0000E)
    assert struct.unpack_from("<3I", arm9_dec, 0x7DFE4) == (0xE1A00007, 0xE3A01001, 0xEBFF63B3)
    struct.pack_into("<3I", arm9_dec, 0x7DFE4, 0xE357000E, 0x03A00001, 0x13A00000)
    assert struct.unpack_from("<I", arm9_dec, 0x576E8)[0] == 0x0A00001F
    struct.pack_into("<I", arm9_dec, 0x576E8, 0xEA00001F)
    assert struct.unpack_from("<2I", arm9_dec, 0x7E0F4) == (0xE92D4038, 0xE59F00FC)
    struct.pack_into("<2I", arm9_dec, 0x7E0F4, 0xE3A00000, 0xE12FFF1E)

    # (7) Result screen Rank & PERFECT!! coordinates (O1 layout)
    for off, orig_w, new_w in (
        (0x69CA0, 0xE3A00038, 0xE3A00083),  # PERFECT!! x: 56 -> 131
        (0x69CA8, 0xE3A000AE, 0xE3A000AF),  # PERFECT!! y: 174 -> 175
        (0x69D64, 0xE3A000D0, 0xE3A00080),  # Rank main x: 208 -> 128
        (0x69D6C, 0xE3A00030, 0xE3A00028),  # Rank main y: 48 -> 40
        (0x69DAC, 0xE3A000D0, 0xE3A00080),  # Rank eff x: 208 -> 128
        (0x69DB4, 0xE3A00030, 0xE3A00028),  # Rank eff y: 48 -> 40
    ):
        assert struct.unpack_from("<I", arm9_dec, off)[0] == orig_w
        struct.pack_into("<I", arm9_dec, off, new_w)

    # (8) Disable O2-only gallery bonus CGs (IsBonusPicAvailable -> 0; IsAllLVCleared Lua wrapper -> 0)
    assert struct.unpack_from("<2I", arm9_dec, 0x575EC) == (0xE92D4010, 0xE24DD010)
    struct.pack_into("<2I", arm9_dec, 0x575EC, 0xE3A00000, 0xE12FFF1E)
    assert struct.unpack_from("<I", arm9_dec, 0x83CCC)[0] == 0xE1A01000
    struct.pack_into("<I", arm9_dec, 0x83CCC, 0xE3A01000)

    # (9) Stage select top screen: disable Sub BG2/BG3 alpha crossfade & keep Sub BG2 ON (preserve 0x87120 BG2 OFF on song select)
    assert struct.unpack_from("<I", arm9_dec, 0x87120)[0] == 0xE3A02018
    for off, orig_w, new_w in (
        (0x87110, 0xEBFEBC31, 0xE1A00000),  # bl 0x020361DC -> nop (skip initial BG2/BG3 alpha blend)
        (0x871E4, 0xEBFEBBFC, 0xE1A00000),  # bl 0x020361DC -> nop (skip per-frame BG2/BG3 alpha blend)
        (0x87238, 0xE5900008, 0xE12FFF1E),  # ldr r0, [r0,#8] -> bx lr (do not hide Sub BG2 on state==0)
    ):
        assert struct.unpack_from("<I", arm9_dec, off)[0] == orig_w
        struct.pack_into("<I", arm9_dec, off, new_w)

    # (10) Track B: menu 3D camera FOV, single-squad difficulty select (IsRivalAvailable -> 0) & solo 3D pose
    #      (in-game scale table 0x0208FE08..4C must remain untouched)
    ingame_scale_tbl = bytes(arm9_dec[0x8FE08:0x8FE4C])
    for off, orig_w, new_w in (
        (0x87AF4, 0xE3A01B5A, 0xE3A01A0F),  # 0x02087AF4 mov r1, #0x16800 -> #0x0F000 (FOV 22.5 -> 15.0 deg)
        (0x57574, 0xE92D4008, 0xE3A00000),  # 0x02057574 IsRivalAvailable: mov r0, #0
        (0x57578, 0xEB000037, 0xE12FFF1E),  # 0x02057578                   bx lr
        (0x889A8, 0xE241393D, 0xE2413936),  # 0x020889A8 sub r3, r1, #0xF4000 -> #0xD8000 (Y = -32)
        (0x88A10, 0xE3A01A29, 0xE24C1A28),  # 0x02088A10 mov r1, #0x29000 -> sub r1, r12, #0x28000 (X = -40; r12 == 0)
        (0x88A1C, 0xE5872008, 0xE587C008),  # 0x02088A1C str r2, [r7,#8] -> str r12, [r7,#8] (Z = 0; r12 == 0 since 0x02088978)
        (0x88A68, 0xE3A0A80E, 0xE24CA80E),  # 0x02088A68 mov r10, #0xE0000 -> sub r10, r12, #0xE0000 (mode2 start/exit X = -224; r12 == 0)
        (0x86D74, 0x00000F33, 0x00000A66),  # 0x02086D74 lvsel scale 0.95 -> 0.65
    ):
        assert struct.unpack_from("<I", arm9_dec, off)[0] == orig_w, f"ARM9 0x{off:X} unexpected bytes"
        struct.pack_into("<I", arm9_dec, off, new_w)
    for off in (0x90404, 0x9040A, 0x90410, 0x90416):  # lvsel RotY 0xE71C -> 0 deg
        assert struct.unpack_from("<H", arm9_dec, off)[0] == 0xE71C, f"ARM9 0x{off:X} unexpected RotY"
        struct.pack_into("<H", arm9_dec, off, 0)
    # lvsel 2D character slide start_x/exit_x[0]: -192 (0xFF40) -> +144 (0x0090) for right-to-left slide
    assert arm9_dec[0x903E2:0x903E4] == b"\x40\xff", f"ARM9 0x903E2 unexpected bytes: {arm9_dec[0x903E2:0x903E4].hex()}"
    arm9_dec[0x903E2:0x903E4] = b"\x90\x00"
    # (11) Track E: O1 12-rank score thresholds (0x8FBBC) and max rank cap 12 -> 11 (4 sites)
    assert struct.unpack_from("<12I", arm9_dec, 0x8FBBC) == O2_RANK_THRESHOLDS_ORIG, "ARM9 0x8FBBC rank table mismatch"
    struct.pack_into("<12I", arm9_dec, 0x8FBBC, *O1_RANK_THRESHOLDS)
    for off, orig_w, new_w in TRACK_E_ARM9_PATCHES:
        assert struct.unpack_from("<I", arm9_dec, off)[0] == orig_w, f"ARM9 0x{off:X} unexpected bytes"
        struct.pack_into("<I", arm9_dec, off, new_w)

    # (12) O1 silent EEPROM save, skip boot music notice (misc/msg), O1 unidirectional audio clock sync
    for off, orig_w, new_w in (
        (0x579CC, 0xE1A06002, 0xE3A06000),  # 0x020579CC mov r6, r2 -> mov r6, #0 (silent save, keeps error handling)
        (0x56A08, 0x03A05007, 0x03A05001),  # 0x02056A08 moveq r5, #0x7 (misc/msg) -> #0x1 (misc/logo -> OV1 0x2000)
        (0x606FC, 0xC5850000, 0xE1A00000),  # 0x020606FC strgt r0, [r5] -> nop (O1 unidirectional audio sync)
    ):
        assert struct.unpack_from("<I", arm9_dec, off)[0] == orig_w, f"ARM9 0x{off:X} unexpected bytes"
        struct.pack_into("<I", arm9_dec, off, new_w)

    assert bytes(arm9_dec[0x8FE08:0x8FE4C]) == ingame_scale_tbl
    r2.arm9 = bytes(arm9_dec)

    # Patch OV0:
    # (1) disable O2 hardcoded auto-skip & "あとN回" counter (0x020AF50C: 23000 -> 0)
    # (2) 0x020AC7E8: let OS15A play its Clear Comic (0x8004) before Result Screen (0x8006)
    # (3) 0x020AEDAC/0x020AEDB8 (+0x6D0C/+0x6D18): tutorial SkipButton is2D=1 -> is2D=0 (3D touch_s)
    #     0x020ADA94/0x020ADA9C (+0x59F4/+0x59FC): in-game/replay SkipButton is2D=1 -> is2D=0 (3D touch_s)
    # (4) Result screen O1 6-item layout table (0x020B0338), HI SCORE! pos, and digit strides
    ov0 = r2.arm9_overlays[0]
    ov0_dec = bytearray(blz_decompress(ov0.data))
    assert len(ov0_dec) == ov0.ram_size == 0x8BA0, f"Unexpected OV0 size: 0x{len(ov0_dec):X}"
    assert struct.unpack_from("<I", ov0_dec, 0x746C)[0] == 23000
    struct.pack_into("<I", ov0_dec, 0x746C, 0)
    assert struct.unpack_from("<II", ov0_dec, 0x83F8) == (1, 10)
    struct.pack_into("<I", ov0_dec, 0x83F8, 0)
    assert struct.unpack_from("<I", ov0_dec, 0x4748)[0] == 0x1A000005
    struct.pack_into("<I", ov0_dec, 0x4748, 0xEA000005)
    assert struct.unpack_from("<I", ov0_dec, 0x6D0C)[0] == 0xE3A01001
    assert struct.unpack_from("<I", ov0_dec, 0x6D18)[0] == 0xE58D1004
    struct.pack_into("<I", ov0_dec, 0x6D0C, 0xE58D1004)
    struct.pack_into("<I", ov0_dec, 0x6D18, 0xE3A01001)
    assert struct.unpack_from("<I", ov0_dec, 0x59F4)[0] == 0xE1A0000A
    assert struct.unpack_from("<I", ov0_dec, 0x59FC)[0] == 0xE58D1004
    struct.pack_into("<I", ov0_dec, 0x59F4, 0xE58D0004)
    struct.pack_into("<I", ov0_dec, 0x59FC, 0xE1A0000A)
    for off, orig_w, new_w in (
        (0x0C7C, 0xE3A0207B, 0xE3A020CC),  # HI SCORE! x: 123 -> 204
        (0x0C9C, 0xE282201C, 0xE2822018),  # HI SCORE! y: Score.y + 28 -> +24
        (0x19CC, 0xE285101C, 0xE2851018),  # state 7 HI SCORE! y: Score.y + 28 -> +24
        (0x0D58, 0xE3A06011, 0xE3A0600C),  # Score stride: 17 -> 12
        (0x0D90, 0xE3A0000E, 0xE3A0000C),  # stat stride: 14 -> 12
    ):
        assert struct.unpack_from("<I", ov0_dec, off)[0] == orig_w
        struct.pack_into("<I", ov0_dec, off, new_w)
    orig_tbl_bytes = b"".join(struct.pack("<Bbbbhh", *row) for row in O2_HK_LAYOUT_TABLE_ORIG)
    new_tbl_bytes = b"".join(struct.pack("<Bbbbhh", *row) for row in O1_HK_LAYOUT_TABLE)
    assert ov0_dec[0x8298 : 0x8298 + 64] == orig_tbl_bytes
    ov0_dec[0x8298 : 0x8298 + 64] = new_tbl_bytes
    ov0.data = bytes(ov0_dec)
    ov0.flags = 0

    # Patch OV6 (Replay / High Score viewer result layout -> O1 6-item layout & stride=12)
    ov6 = r2.arm9_overlays[6]
    ov6_dec = bytearray(blz_decompress(ov6.data))
    assert len(ov6_dec) == ov6.ram_size == 0xA600, f"Unexpected OV6 size: 0x{len(ov6_dec):X}"
    for off, orig_w, new_w in (
        (0x9A30, 0xE3A05011, 0xE3A0500C),  # Score stride: 17 -> 12
        (0x9A6C, 0xE3A0000E, 0xE3A0000C),  # stat stride: 14 -> 12
    ):
        assert struct.unpack_from("<I", ov6_dec, off)[0] == orig_w
        struct.pack_into("<I", ov6_dec, off, new_w)
    assert ov6_dec[0x9FF8 : 0x9FF8 + 64] == orig_tbl_bytes
    ov6_dec[0x9FF8 : 0x9FF8 + 64] = new_tbl_bytes
    assert ov6_dec[0xA060 : 0xA060 + 8] == struct.pack("<Bbbbhh", 3, 28, -29, -2, 107, 27)
    assert ov6_dec[0xA068 : 0xA068 + 8] == struct.pack("<Bbbbhh", 3, 29, -29, -3, 107, 50)
    ov6_dec[0xA060 : 0xA060 + 8] = struct.pack("<Bbbbhh", 3, 28, 0, 0, 300, 220)
    ov6_dec[0xA068 : 0xA068 + 8] = struct.pack("<Bbbbhh", 3, 29, 0, 0, 300, 220)
    ov6.data = bytes(ov6_dec)
    ov6.flags = 0

    # Patch OV2 (Track C #7): gallery full-screen CG replay guard (beq -> b), stored uncompressed like OV0/OV1/OV6
    ov2 = r2.arm9_overlays[2]
    assert ov2.overlay_id == 2 and ov2.ram_address == 0x020A80A0
    assert ov2.flags & 0x01000000, f"OV2 expected compressed in O2, flags=0x{ov2.flags:X}"
    ov2_dec = bytearray(blz_decompress(ov2.data))
    assert len(ov2_dec) == ov2.ram_size == 0x7940, f"Unexpected OV2 size: 0x{len(ov2_dec):X}"
    for off, orig_w, new_w in TRACK_C_OV2_PATCHES:
        assert struct.unpack_from("<I", ov2_dec, off)[0] == orig_w, f"OV2 0x{off:X} unexpected bytes"
        struct.pack_into("<I", ov2_dec, off, new_w)
    # Track E: OV2 rank screen bottom layout, remaining score display, and max rank 12 -> 11
    assert struct.unpack_from("<I", ov2_dec, 0x3584)[0] == 0xE3A00009, "OV2 0x3584 Score1 spacing mismatch"
    assert struct.unpack_from("<I", ov2_dec, 0x35E4)[0] == 0xE3A00009, "OV2 0x35E4 Score2 spacing mismatch"
    for off, orig_w, new_w in TRACK_E_OV2_PATCHES:
        assert off not in (0x18A0, 0x1B44)
        assert struct.unpack_from("<I", ov2_dec, off)[0] == orig_w, f"OV2 0x{off:X} unexpected bytes"
        struct.pack_into("<I", ov2_dec, off, new_w)
    # Gallery mode==8 cutscene entry/exit hooks & code cave (+0x7940..+0x79C0, non-overlapping with #7/Track E)
    for off, orig_w, new_w in OV2_GALLERY_REPLAY_HOOKS:
        assert struct.unpack_from("<I", ov2_dec, off)[0] == orig_w, f"OV2 0x{off:X} unexpected bytes"
        struct.pack_into("<I", ov2_dec, off, new_w)
    ov2_dec.extend(OV2_GALLERY_REPLAY_CAVE)
    assert len(ov2_dec) == OV2_NEW_SIZE == 0x79C0
    ov2.data = bytes(ov2_dec)
    ov2.ram_size = OV2_NEW_SIZE
    ov2.flags = 0

    # 3. Patch sound_data.sdat
    print("Patching data/sound_data.sdat...")
    s1 = SdatArchive.from_bytes(r1.files["data/sound_data.sdat"])
    s2 = SdatArchive.from_bytes(r2.files["data/sound_data.sdat"])

    # Tutorial cutscene SE (slot 100) + rendered tutorial BGM streams (STRM[2001..2006])
    tut_strms = import_o1_tutorial_audio(s2, s1)
    tut_seq = convert_seq_v9_to_v13(
        decompress_auto(r1.files["data/seq/s00_t.seq_"]),
        decompress_auto(r2.files["data/seq/TUT_t.seq_"]),
        "TUT_t.oml",
        strms_override=tut_strms,
    )
    r2.files["data/seq/TUT_t.seq_"] = lz77_compress(tut_seq)
    seq_count += 1

    # Title, World Map, and Menu BGM streams + Title_Slide SE + Difficulty Select voices
    for strm_id in (0, 1, 2):
        s2.import_strm(strm_id, s1, strm_id)
    restore_title_slide_se(s2, s1)
    restore_difficulty_select_voices(s2, s1)

    # Interlude BGM for block/0..6 (preserves O2 slot 58 for block/7 / OS15B)
    s2.import_seqarc(51, s1, 51)
    for bid in (51, 52, 53, 54):
        s2.import_wavearc(bid, s1, bid)
        s2.import_bank(bid, s1, bid)

    # Gameplay Hit SE: O1 SEQARC/BANK 0..3 (HIT_SE_M1/M2/F1/F2), remapping O1 WAVE_HITCM (2 -> free slot 5)
    for wid in (0, 1, 3, 4):
        s2.import_wavearc(wid, s1, wid)
    s2.import_wavearc(5, s1, 2)
    for hid in (0, 1, 2, 3):
        s2.import_seqarc(hid, s1, hid)
        s2.import_bank(hid, s1, hid, wa_remap={2: 5})

    # Shared O1 WAVEARCs (all verified free in O2)
    for wid in (59, 79, 96):
        s2.import_wavearc(wid, s1, wid)
    # Downsample the high-rate ADPCM SWAVs of WAVE_MOVCMA to keep the 600 KB sound heap from overflowing
    wa96 = s2.wavearcs[96]
    s2.files[wa96.file_id] = downsample_swar_adpcm(s2.files[wa96.file_id], 16000)

    # Import O1 CLRCM_SE (48) into free slot 47, and O1 CLR15_SE (49) into free slot 49 for O1 Ending.
    # Preserve BANK[49] unpruned (SA[49][127] uses Track 1/2 & subroutines for progs 1,3,7,8 -> WA[50]),
    # and downsample only the ported SDAT's WA[50] to 10 kHz (after import_o1_tutorial_audio) to stay < 580 KB.
    s2.import_wavearc(47, s1, 48)
    s2.import_seqarc(47, s1, 48, bank_remap={48: 47})
    s2.import_bank(47, s1, 48, wa_remap={48: 47})
    s2.import_wavearc(50, s1, 50)
    wa50 = s2.wavearcs[50]
    s2.files[wa50.file_id] = downsample_swar_adpcm(s2.files[wa50.file_id], 10000)
    s2.import_seqarc(49, s1, 49)
    s2.import_bank(
        49,
        s1,
        49,
        wa_remap={48: 47},
        prune_ssar=None,
    )

    strm_imported = 0
    for st in stages:
        # STRM range for stage st: [st*100 .. st*100 + 99]
        for sid in range(st * 100, st * 100 + 100):
            if sid < len(s1.strms) and s1.strms[sid] is not None:
                s2.import_strm(sid, s1, sid)
                strm_imported += 1

        # OVER (60+st), OPEN (80+st), MOV (100+st)
        for base in (60, 80, 100):
            rec_id = base + st
            if rec_id < len(s1.wavearcs) and s1.wavearcs[rec_id] is not None:
                s2.import_wavearc(rec_id, s1, rec_id)
            if rec_id < len(s1.seqarcs) and s1.seqarcs[rec_id] is not None:
                s2.import_seqarc(rec_id, s1, rec_id)
            if rec_id < len(s1.banks) and s1.banks[rec_id] is not None:
                # Ensure all referenced WAVEARCs are imported
                for wa in s1.banks[rec_id].wave_arcs:
                    if wa != 0xFFFF and s2.wavearcs[wa] is None:
                        s2.import_wavearc(wa, s1, wa)
                s2.import_bank(
                    rec_id,
                    s1,
                    rec_id,
                    prune_ssar=s1.files[s1.seqarcs[rec_id].file_id] if base == 100 else None,
                )

        # Stage Help Call Voice (CALL01..CALL15 -> O2 CALL_S* mapped by stage table order)
        src_call = 200 + st
        dst_call = O1_STAGE_TO_O2_CALL_ID[st]
        s2.import_wavearc(dst_call, s1, src_call)
        s2.import_seqarc(dst_call, s1, src_call, bank_remap={src_call: dst_call})
        s2.import_bank(
            dst_call,
            s1,
            src_call,
            wa_remap={src_call: dst_call},
            prune_ssar=s1.files[s1.seqarcs[src_call].file_id],
        )

    sdat_bytes = s2.to_bytes()
    r2.files["data/sound_data.sdat"] = sdat_bytes

    # Replace NDS banner/icon with O1 source banner (preserves O2 GameCode AO2J in header)
    if r1.banner:
        r2.banner = r1.banner

    out_parent = os.path.dirname(os.path.abspath(out_path))
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)
    print(f"Writing output ROM: {out_path}")
    rom_total_size = r2.save(out_path)
    with open(out_path, "rb") as rf:
        used_size = struct.unpack_from("<I", rf.read(0x200), 0x80)[0]
    assert used_size <= 128 * 1024 * 1024, f"Output ROM exceeds 128 MB: {used_size}"

    summary = {
        "stages": stages,
        "seq_count": seq_count,
        "oml_count": oml_count,
        "omv_2d_count": omv_count + shared_copied,
        "strm_imported": strm_imported,
        "sdat_mb": len(sdat_bytes) / (1024 * 1024),
        "used_mb": used_size / (1024 * 1024),
        "rom_mb": rom_total_size / (1024 * 1024),
    }
    print("Build summary:", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Port Ouendan 1 stages onto Ouendan 2 ROM.")
    parser.add_argument("--o1", default=DEFAULT_O1)
    parser.add_argument("--o2", default=DEFAULT_O2)
    parser.add_argument("--output", default=DEFAULT_OUT)
    parser.add_argument("--stages", default="all", help="'all' or comma-separated stage numbers 1..15")
    args = parser.parse_args()
    stages = parse_stage_list(args.stages)
    build_port(args.o1, args.o2, args.output, stages)


if __name__ == "__main__":
    main()
