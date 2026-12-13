"""Nintendo DS ROM reader and writer preserving ARM9/ARM7/overlays and rebuilding NitroFS."""

from dataclasses import dataclass
import math
import struct


def crc16_modbus(data: bytes) -> int:
    """Compute Nintendo DS header CRC-16 (poly 0xA001 reflected, init 0xFFFF)."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def align_up(val: int, align: int) -> int:
    return (val + align - 1) & ~(align - 1)


BANNER_VERSION_SIZES = {
    0x0001: 0x840,
    0x0002: 0x940,
    0x0003: 0xA40,
    0x0103: 0x23C0,
}


def banner_size_for_version(version: int) -> int:
    """Return expected NDS banner byte size for the given banner version."""
    return BANNER_VERSION_SIZES.get(version, 0x840)


def validate_banner_crc(banner: bytes) -> None:
    """Validate NDS banner internal CRC16 fields according to banner version."""
    if len(banner) < 0x840:
        raise ValueError(f"Banner too small: 0x{len(banner):X} < 0x840")
    ver = struct.unpack_from("<H", banner, 0x00)[0]
    expected_sz = banner_size_for_version(ver)
    if len(banner) < expected_sz:
        raise ValueError(
            f"Banner version 0x{ver:04X} requires 0x{expected_sz:X} bytes, got 0x{len(banner):X}"
        )
    checks = [(0x02, 0x20, 0x840)]
    if ver >= 0x0002:
        checks.append((0x04, 0x20, 0x940))
    if ver >= 0x0003:
        checks.append((0x06, 0x20, 0xA40))
    if ver >= 0x0103:
        checks.append((0x08, 0x1240, 0x23C0))
    for crc_off, start, end in checks:
        stored = struct.unpack_from("<H", banner, crc_off)[0]
        calc = crc16_modbus(banner[start:end])
        if stored != calc:
            raise ValueError(
                f"Banner CRC16 mismatch at 0x{crc_off:02X} (ver 0x{ver:04X}): "
                f"stored 0x{stored:04X} != calc 0x{calc:04X}"
            )


@dataclass
class OverlayEntry:
    overlay_id: int
    ram_address: int
    ram_size: int
    bss_size: int
    sinit_start: int
    sinit_end: int
    file_id: int
    flags: int
    data: bytes


class NdsRom:
    """In-memory representation of a Nintendo DS ROM image."""

    def __init__(self) -> None:
        self.header = bytearray(0x200)
        self.arm9_pre_padding = b""  # rare gap before arm9_off if any
        self.arm9 = b""
        self.arm9_post_extra = b""  # Nitro SDK footer after arm9_size if present
        self.arm7 = b""
        self.arm9_overlays: list[OverlayEntry] = []
        self.arm7_overlays: list[OverlayEntry] = []
        self.banner = b""
        self.files: dict[str, bytes] = {}
        self.rsa_signature = b""

    @classmethod
    def from_file(cls, path: str) -> "NdsRom":
        rom = cls()
        with open(path, "rb") as f:
            raw = f.read()

        rom.header = bytearray(raw[:0x200])
        arm9_off, _, _, arm9_sz = struct.unpack_from("<4I", rom.header, 0x20)
        arm7_off, _, _, arm7_sz = struct.unpack_from("<4I", rom.header, 0x30)
        fnt_off, fnt_sz = struct.unpack_from("<2I", rom.header, 0x40)
        fat_off, fat_sz = struct.unpack_from("<2I", rom.header, 0x48)
        arm9_ovl_off, arm9_ovl_sz = struct.unpack_from("<2I", rom.header, 0x50)
        arm7_ovl_off, arm7_ovl_sz = struct.unpack_from("<2I", rom.header, 0x58)
        banner_off = struct.unpack_from("<I", rom.header, 0x68)[0]

        # Preserve header + everything between 0x200 and arm9_off (e.g. 0x200..0x4000 RSA/padding)
        rom.arm9_pre_padding = raw[0x200:arm9_off]
        rom.arm9 = raw[arm9_off : arm9_off + arm9_sz]
        # Check for 12-byte Nitro SDK footer (0xDEC00621 magic or similar) right after arm9
        after_arm9_off = arm9_off + arm9_sz
        next_after_arm9 = arm9_ovl_off if arm9_ovl_sz else arm7_off
        if next_after_arm9 > after_arm9_off and raw[after_arm9_off : after_arm9_off + 4] == b"\x21\x06\xc0\xde":
            rom.arm9_post_extra = raw[after_arm9_off : after_arm9_off + 12]

        rom.arm7 = raw[arm7_off : arm7_off + arm7_sz]

        fat = [struct.unpack_from("<2I", raw, fat_off + i * 8) for i in range(fat_sz // 8)]

        if arm9_ovl_sz:
            for i in range(arm9_ovl_sz // 32):
                ov = struct.unpack_from("<8I", raw, arm9_ovl_off + i * 32)
                st, en = fat[ov[6]]
                rom.arm9_overlays.append(OverlayEntry(*ov, data=raw[st:en]))

        if arm7_ovl_sz:
            for i in range(arm7_ovl_sz // 32):
                ov = struct.unpack_from("<8I", raw, arm7_ovl_off + i * 32)
                st, en = fat[ov[6]]
                rom.arm7_overlays.append(OverlayEntry(*ov, data=raw[st:en]))

        if banner_off:
            banner_ver = struct.unpack_from("<H", raw, banner_off)[0]
            banner_sz = banner_size_for_version(banner_ver)
            rom.banner = raw[banner_off : banner_off + banner_sz]

        # Parse FNT
        fnt = raw[fnt_off : fnt_off + fnt_sz]

        def walk(dir_id: int, prefix: str) -> None:
            sub_off, fid, _ = struct.unpack_from("<IHH", fnt, (dir_id - 0xF000) * 8)
            pos = sub_off
            while True:
                b = fnt[pos]
                pos += 1
                if b == 0:
                    break
                is_dir = (b & 0x80) != 0
                length = b & 0x7F
                name = fnt[pos : pos + length].decode("cp932", errors="surrogateescape")
                pos += length
                if is_dir:
                    sub_id = struct.unpack_from("<H", fnt, pos)[0]
                    pos += 2
                    walk(sub_id, prefix + name + "/")
                else:
                    st, en = fat[fid]
                    rom.files[prefix + name] = raw[st:en]
                    fid += 1

        walk(0xF000, "")
        return rom

    def _build_fnt_and_file_order(self) -> tuple[bytes, list[bytes]]:
        """Build NitroFS FNT and ordered list of named file payloads.

        Overlay file IDs come before named files, starting at base_fid.
        """
        base_fid = len(self.arm9_overlays) + len(self.arm7_overlays)

        # Build directory tree
        # Node: {"dirs": {name: node}, "files": {name: data}}
        root: dict = {"dirs": {}, "files": {}}
        for path, data in self.files.items():
            parts = path.split("/")
            cur = root
            for d in parts[:-1]:
                if d not in cur["dirs"]:
                    cur["dirs"][d] = {"dirs": {}, "files": {}}
                cur = cur["dirs"][d]
            cur["files"][parts[-1]] = data

        # Assign directory IDs in deterministic BFS/DFS order (0xF000 = root)
        dir_nodes: list[tuple[int, int, dict]] = []  # (dir_id, parent_id, node)

        def assign_ids(node: dict, my_id: int, parent_id: int) -> None:
            dir_nodes.append((my_id, parent_id, node))
            for dname in sorted(node["dirs"], key=str.lower):
                child_id = 0xF000 + len(dir_nodes)
                node["dirs"][dname]["_id"] = child_id
                assign_ids(node["dirs"][dname], child_id, my_id)

        root["_id"] = 0xF000
        # Root's parent field in FNT is total number of directories!
        assign_ids(root, 0xF000, 0)
        num_dirs = len(dir_nodes)

        dir_table = bytearray(num_dirs * 8)
        subtables = bytearray()
        ordered_payloads: list[bytes] = []
        next_fid = base_fid

        for idx, (dir_id, parent_id, node) in enumerate(dir_nodes):
            sub_off = num_dirs * 8 + len(subtables)
            first_fid = next_fid
            parent_field = num_dirs if idx == 0 else parent_id
            struct.pack_into("<IHH", dir_table, idx * 8, sub_off, first_fid, parent_field)

            # Entries: NitroFS sorts subdirectories and files together or dirs/files;
            # standard ndstool emits files then dirs (or sorted together). Either works with FS_OpenFile.
            # Sorting case-insensitively matches standard Nitro SDK conventions.
            entries: list[tuple[str, bool]] = [(d, True) for d in node["dirs"]] + [
                (fn, False) for fn in node["files"]
            ]
            entries.sort(key=lambda item: (item[0].lower(), item[0]))

            for name, is_dir in entries:
                nb = name.encode("cp932", errors="surrogateescape")
                if is_dir:
                    subtables.append(0x80 | len(nb))
                    subtables.extend(nb)
                    subtables.extend(struct.pack("<H", node["dirs"][name]["_id"]))
                else:
                    subtables.append(len(nb))
                    subtables.extend(nb)
                    ordered_payloads.append(node["files"][name])
                    next_fid += 1
            subtables.append(0)

        fnt = bytes(dir_table) + bytes(subtables)
        return fnt, ordered_payloads

    def to_bytes(self) -> bytes:
        """Serialize the modified ROM to an aligned, checksummed NDS image."""
        hdr = bytearray(self.header)
        out = bytearray(0x200)  # placeholder for header
        out.extend(self.arm9_pre_padding)

        # 1. ARM9
        arm9_off = len(out)
        out.extend(self.arm9)
        out.extend(self.arm9_post_extra)
        while len(out) % 4:
            out.append(0xFF)

        # 2. ARM9 Overlays table (update file_ids 0..N-1)
        if self.arm9_overlays:
            arm9_ovl_off = len(out)
            for i, ov in enumerate(self.arm9_overlays):
                ov.file_id = i
                out.extend(
                    struct.pack(
                        "<8I",
                        ov.overlay_id,
                        ov.ram_address,
                        ov.ram_size,
                        ov.bss_size,
                        ov.sinit_start,
                        ov.sinit_end,
                        ov.file_id,
                        ov.flags,
                    )
                )
            arm9_ovl_sz = len(self.arm9_overlays) * 32
        else:
            arm9_ovl_off = 0
            arm9_ovl_sz = 0
        while len(out) % 4:
            out.append(0xFF)

        # 3. ARM7
        arm7_off = len(out)
        out.extend(self.arm7)
        while len(out) % 4:
            out.append(0xFF)

        # 4. ARM7 Overlays table
        ovl_base7 = len(self.arm9_overlays)
        if self.arm7_overlays:
            arm7_ovl_off = len(out)
            for i, ov in enumerate(self.arm7_overlays):
                ov.file_id = ovl_base7 + i
                out.extend(
                    struct.pack(
                        "<8I",
                        ov.overlay_id,
                        ov.ram_address,
                        ov.ram_size,
                        ov.bss_size,
                        ov.sinit_start,
                        ov.sinit_end,
                        ov.file_id,
                        ov.flags,
                    )
                )
            arm7_ovl_sz = len(self.arm7_overlays) * 32
        else:
            arm7_ovl_off = 0
            arm7_ovl_sz = 0
        while len(out) % 4:
            out.append(0xFF)

        # 5. FNT
        fnt_data, named_payloads = self._build_fnt_and_file_order()
        fnt_off = len(out)
        fnt_sz = len(fnt_data)
        out.extend(fnt_data)
        while len(out) % 4:
            out.append(0xFF)

        # 6. FAT placeholder
        all_payloads = (
            [ov.data for ov in self.arm9_overlays]
            + [ov.data for ov in self.arm7_overlays]
            + named_payloads
        )
        fat_off = len(out)
        fat_sz = len(all_payloads) * 8
        out.extend(b"\x00" * fat_sz)
        while len(out) % 4:
            out.append(0xFF)

        # 7. Banner (icon/title)
        if self.banner:
            validate_banner_crc(self.banner)
            banner_off = len(out)
            out.extend(self.banner)
            while len(out) % 4:
                out.append(0xFF)
        else:
            banner_off = 0

        # 8. File Data + populate FAT
        fat_buf = bytearray(fat_sz)
        for fid, payload in enumerate(all_payloads):
            # Align each file to 4 bytes (some DS drivers/streams benefit from 4-byte alignment)
            while len(out) % 4:
                out.append(0xFF)
            st = len(out)
            out.extend(payload)
            en = len(out)
            struct.pack_into("<2I", fat_buf, fid * 8, st, en)

        out[fat_off : fat_off + fat_sz] = fat_buf
        while len(out) % 4:
            out.append(0xFF)

        used_rom_size = len(out)
        # Round up cartridge size byte (device capacity = log2(size) - 17, e.g. 128MB = 2^27 -> 10)
        cap_bits = max(17, math.ceil(math.log2(max(used_rom_size, 1 << 17))))
        rom_total_size = 1 << cap_bits
        hdr[0x14] = cap_bits - 17

        # Update header offsets & sizes
        struct.pack_into("<I", hdr, 0x20, arm9_off)
        struct.pack_into("<I", hdr, 0x2C, len(self.arm9))
        struct.pack_into("<I", hdr, 0x30, arm7_off)
        struct.pack_into("<I", hdr, 0x3C, len(self.arm7))
        struct.pack_into("<2I", hdr, 0x40, fnt_off, fnt_sz)
        struct.pack_into("<2I", hdr, 0x48, fat_off, fat_sz)
        struct.pack_into("<2I", hdr, 0x50, arm9_ovl_off, arm9_ovl_sz)
        struct.pack_into("<2I", hdr, 0x58, arm7_ovl_off, arm7_ovl_sz)
        struct.pack_into("<I", hdr, 0x68, banner_off)
        struct.pack_into("<I", hdr, 0x80, used_rom_size)

        # Recompute header CRC16 at 0x15E
        crc = crc16_modbus(bytes(hdr[:0x15E]))
        struct.pack_into("<H", hdr, 0x15E, crc)
        out[0:0x200] = hdr

        # Pad to power-of-2 ROM size with 0xFF
        if len(out) < rom_total_size:
            out.extend(b"\xFF" * (rom_total_size - len(out)))

        return bytes(out)

    def save(self, path: str) -> int:
        data = self.to_bytes()
        with open(path, "wb") as f:
            f.write(data)
        return len(data)
