"""Nintendo DS Nitro SDAT parser, patcher, and builder."""

from dataclasses import dataclass, field
import struct


def align_up(val: int, align: int) -> int:
    return (val + align - 1) & ~(align - 1)


def patch_ssar_banks(ssar_data: bytes, bank_remap: dict[int, int]) -> bytes:
    """Remap internal bank_id fields in a Nitro SSAR binary."""
    if ssar_data[:4] != b"SSAR":
        raise ValueError(f"Expected SSAR magic, got {ssar_data[:4]!r}")
    buf = bytearray(ssar_data)
    nseq = struct.unpack_from("<I", buf, 0x1C)[0]
    for j in range(nseq):
        rec_off = 0x20 + j * 12
        seq_off, bnk = struct.unpack_from("<IH", buf, rec_off)
        if seq_off != 0xFFFFFFFF and bnk in bank_remap:
            struct.pack_into("<H", buf, rec_off + 4, bank_remap[bnk])
    return bytes(buf)


@dataclass
class SeqRecord:
    file_id: int
    unk: int
    bank_id: int
    vol: int
    cpr: int
    ppr: int
    ply: int
    pad: int = 0
    name: str = ""


@dataclass
class SeqArcRecord:
    file_id: int
    unk: int
    name: str = ""
    sub_names: list[str] = field(default_factory=list)


@dataclass
class BankRecord:
    file_id: int
    unk: int
    wave_arcs: list[int]  # 4 uint16s (0xFFFF = unused)
    name: str = ""


@dataclass
class WaveArcRecord:
    file_id: int
    flags: int  # upper 16 bits (e.g. 0x0100 or 0)
    name: str = ""


@dataclass
class StrmRecord:
    file_id: int
    unk: int
    vol: int
    prio: int
    ply: int
    pad: bytes = b"\x00\x00\x00\x00\x00"
    name: str = ""


class SdatArchive:
    """Editable Nitro SDAT sound archive."""

    def __init__(self) -> None:
        self.header_rest = b""
        self.files: list[bytes] = []
        self.seqs: list[SeqRecord | None] = []
        self.seqarcs: list[SeqArcRecord | None] = []
        self.banks: list[BankRecord | None] = []
        self.wavearcs: list[WaveArcRecord | None] = []
        self.players: list[bytes | None] = []
        self.groups: list[bytes | None] = []
        self.player2s: list[bytes | None] = []
        self.player_names: list[str] = []
        self.group_names: list[str] = []
        self.player2_names: list[str] = []
        self.strms: list[StrmRecord | None] = []

    @classmethod
    def from_bytes(cls, data: bytes) -> "SdatArchive":
        if data[:4] != b"SDAT":
            raise ValueError("Not an SDAT archive")
        sdat = cls()
        symb_off, symb_sz, info_off, info_sz, fat_off, fat_sz, file_off, file_sz = (
            struct.unpack_from("<8I", data, 0x10)
        )

        # Parse FAT & FILE blobs
        fat_cnt = struct.unpack_from("<I", data, fat_off + 8)[0]
        for i in range(fat_cnt):
            off, sz = struct.unpack_from("<II", data, fat_off + 12 + i * 16)
            sdat.files.append(data[off : off + sz])

        # Helper to read SYMB names
        def read_cstr(abs_off: int) -> str:
            if abs_off == 0:
                return ""
            end = data.find(b"\x00", abs_off)
            return data[abs_off:end].decode("ascii", errors="replace")

        def read_symb_list(rec_idx: int) -> list[str]:
            if not symb_off:
                return []
            roff = struct.unpack_from("<I", data, symb_off + 8 + rec_idx * 4)[0]
            if not roff:
                return []
            cnt = struct.unpack_from("<I", data, symb_off + roff)[0]
            res = []
            for i in range(cnt):
                noff = struct.unpack_from("<I", data, symb_off + roff + 4 + i * 4)[0]
                res.append(read_cstr(symb_off + noff) if noff else "")
            return res

        seq_names = read_symb_list(0)
        bank_names = read_symb_list(2)
        wa_names = read_symb_list(3)
        sdat.player_names = read_symb_list(4)
        sdat.group_names = read_symb_list(5)
        sdat.player2_names = read_symb_list(6)
        strm_names = read_symb_list(7)

        # SEQARC SYMB has (name_off, sub_list_off)
        sa_names: list[tuple[str, list[str]]] = []
        if symb_off:
            roff = struct.unpack_from("<I", data, symb_off + 8 + 1 * 4)[0]
            if roff:
                cnt = struct.unpack_from("<I", data, symb_off + roff)[0]
                for i in range(cnt):
                    noff, sub_off = struct.unpack_from("<II", data, symb_off + roff + 4 + i * 8)
                    nm = read_cstr(symb_off + noff) if noff else ""
                    subs: list[str] = []
                    if sub_off:
                        scnt = struct.unpack_from("<I", data, symb_off + sub_off)[0]
                        for j in range(scnt):
                            snoff = struct.unpack_from("<I", data, symb_off + sub_off + 4 + j * 4)[0]
                            subs.append(read_cstr(symb_off + snoff) if snoff else "")
                    sa_names.append((nm, subs))

        def get_info_offs(rec_idx: int) -> list[int]:
            roff = struct.unpack_from("<I", data, info_off + 8 + rec_idx * 4)[0]
            if not roff:
                return []
            cnt = struct.unpack_from("<I", data, info_off + roff)[0]
            return [struct.unpack_from("<I", data, info_off + roff + 4 + i * 4)[0] for i in range(cnt)]

        # 0: SEQ
        for i, eoff in enumerate(get_info_offs(0)):
            if eoff == 0:
                sdat.seqs.append(None)
            else:
                fid, unk, bank, vol, cpr, ppr, ply, pad = struct.unpack_from(
                    "<HHHBBBBH", data, info_off + eoff
                )
                nm = seq_names[i] if i < len(seq_names) else ""
                sdat.seqs.append(SeqRecord(fid, unk, bank, vol, cpr, ppr, ply, pad, nm))

        # 1: SEQARC
        for i, eoff in enumerate(get_info_offs(1)):
            if eoff == 0:
                sdat.seqarcs.append(None)
            else:
                fid, unk = struct.unpack_from("<HH", data, info_off + eoff)
                nm, subs = sa_names[i] if i < len(sa_names) else ("", [])
                sdat.seqarcs.append(SeqArcRecord(fid, unk, nm, subs))

        # 2: BANK
        for i, eoff in enumerate(get_info_offs(2)):
            if eoff == 0:
                sdat.banks.append(None)
            else:
                fid, unk, w0, w1, w2, w3 = struct.unpack_from("<HH4H", data, info_off + eoff)
                nm = bank_names[i] if i < len(bank_names) else ""
                sdat.banks.append(BankRecord(fid, unk, [w0, w1, w2, w3], nm))

        # 3: WAVEARC
        for i, eoff in enumerate(get_info_offs(3)):
            if eoff == 0:
                sdat.wavearcs.append(None)
            else:
                fid, flags = struct.unpack_from("<HH", data, info_off + eoff)
                nm = wa_names[i] if i < len(wa_names) else ""
                sdat.wavearcs.append(WaveArcRecord(fid, flags, nm))

        # 4: PLAYER (8 bytes)
        for eoff in get_info_offs(4):
            sdat.players.append(data[info_off + eoff : info_off + eoff + 8] if eoff else None)

        # 5: GROUP (expected empty in Ouendan)
        for eoff in get_info_offs(5):
            if eoff == 0:
                sdat.groups.append(None)
            else:
                gcnt = struct.unpack_from("<I", data, info_off + eoff)[0]
                sdat.groups.append(data[info_off + eoff : info_off + eoff + 4 + gcnt * 8])

        # 6: PLAYER2 (24 bytes)
        for eoff in get_info_offs(6):
            sdat.player2s.append(data[info_off + eoff : info_off + eoff + 24] if eoff else None)

        # 7: STRM (12 bytes)
        for i, eoff in enumerate(get_info_offs(7)):
            if eoff == 0:
                sdat.strms.append(None)
            else:
                fid, unk, vol, prio, ply, pad = struct.unpack_from(
                    "<HHBBB5s", data, info_off + eoff
                )
                nm = strm_names[i] if i < len(strm_names) else ""
                sdat.strms.append(StrmRecord(fid, unk, vol, prio, ply, pad, nm))

        return sdat

    def _ensure_len(self, lst: list, idx: int) -> None:
        while len(lst) <= idx:
            lst.append(None)

    def _file_ref_count(self, fid: int) -> int:
        cnt = 0
        for lst in (self.seqs, self.seqarcs, self.banks, self.wavearcs, self.strms):
            for rec in lst:
                if rec is not None and rec.file_id == fid:
                    cnt += 1
        return cnt

    def add_or_replace_file(self, data: bytes, old_file_id: int | None = None) -> int:
        if (
            old_file_id is not None
            and 0 <= old_file_id < len(self.files)
            and self._file_ref_count(old_file_id) <= 1
        ):
            self.files[old_file_id] = data
            return old_file_id
        self.files.append(data)
        return len(self.files) - 1

    def import_strm(self, dst_id: int, src: "SdatArchive", src_id: int) -> None:
        rec = src.strms[src_id]
        if rec is None:
            return
        self._ensure_len(self.strms, dst_id)
        existing = self.strms[dst_id]
        old_fid = existing.file_id if existing is not None else None
        new_fid = self.add_or_replace_file(src.files[rec.file_id], old_fid)
        self.strms[dst_id] = StrmRecord(
            file_id=new_fid,
            unk=rec.unk,
            vol=rec.vol,
            prio=rec.prio,
            ply=rec.ply,
            pad=rec.pad,
            name=rec.name,
        )

    def import_wavearc(self, dst_id: int, src: "SdatArchive", src_id: int) -> None:
        rec = src.wavearcs[src_id]
        if rec is None:
            return
        self._ensure_len(self.wavearcs, dst_id)
        existing = self.wavearcs[dst_id]
        old_fid = existing.file_id if existing is not None else None
        new_fid = self.add_or_replace_file(src.files[rec.file_id], old_fid)
        self.wavearcs[dst_id] = WaveArcRecord(file_id=new_fid, flags=rec.flags, name=rec.name)

    def import_seqarc(
        self,
        dst_id: int,
        src: "SdatArchive",
        src_id: int,
        bank_remap: dict[int, int] | None = None,
    ) -> None:
        rec = src.seqarcs[src_id]
        if rec is None:
            return
        self._ensure_len(self.seqarcs, dst_id)
        existing = self.seqarcs[dst_id]
        old_fid = existing.file_id if existing is not None else None
        payload = src.files[rec.file_id]
        if bank_remap:
            payload = patch_ssar_banks(payload, bank_remap)
        new_fid = self.add_or_replace_file(payload, old_fid)
        self.seqarcs[dst_id] = SeqArcRecord(
            file_id=new_fid, unk=rec.unk, name=rec.name, sub_names=list(rec.sub_names)
        )

    def import_bank(
        self,
        dst_id: int,
        src: "SdatArchive",
        src_id: int,
        wa_remap: dict[int, int] | None = None,
        prune_ssar: bytes | None = None,
    ) -> None:
        rec = src.banks[src_id]
        if rec is None:
            return
        self._ensure_len(self.banks, dst_id)
        existing = self.banks[dst_id]
        old_fid = existing.file_id if existing is not None else None
        payload = src.files[rec.file_id]
        keep_slots = None
        if prune_ssar is not None:
            payload, keep_slots = prune_sbnk_unused_programs(payload, get_ssar_used_programs(prune_ssar))
        new_fid = self.add_or_replace_file(payload, old_fid)
        remapped_was = [
            wa_remap.get(w, w) if (wa_remap and w != 0xFFFF) else w for w in rec.wave_arcs
        ]
        if keep_slots is not None:
            remapped_was = [w if i in keep_slots else 0xFFFF for i, w in enumerate(remapped_was)]
        self.banks[dst_id] = BankRecord(
            file_id=new_fid, unk=rec.unk, wave_arcs=remapped_was, name=rec.name
        )

    def _build_symb(self) -> bytes:
        # Header: "SYMB" + size + 8 uint32 offsets + 24 zero bytes = 0x40 bytes
        blk = bytearray(0x40)
        blk[0:4] = b"SYMB"
        str_pool = bytearray()
        str_cache: dict[str, int] = {}

        def intern_str(s: str) -> int:
            if not s:
                return 0
            if s in str_cache:
                return str_cache[s]
            off = len(str_pool)
            str_pool.extend(s.encode("ascii", errors="replace") + b"\x00")
            str_cache[s] = off
            return off

        # First write all pointer tables, remembering string patches (offset_in_blk -> str_rel_off)
        patches: list[tuple[int, int]] = []

        def write_simple_table(rec_idx: int, names: list[str]) -> None:
            struct.pack_into("<I", blk, 8 + rec_idx * 4, len(blk))
            blk.extend(struct.pack("<I", len(names)))
            for nm in names:
                p_off = len(blk)
                blk.extend(b"\x00\x00\x00\x00")
                if nm:
                    patches.append((p_off, intern_str(nm)))

        # 0: SEQ
        write_simple_table(0, [r.name if r else "" for r in self.seqs])

        # 1: SEQARC (entries are (name_off, sub_list_off))
        struct.pack_into("<I", blk, 8 + 1 * 4, len(blk))
        blk.extend(struct.pack("<I", len(self.seqarcs)))
        sa_entry_start = len(blk)
        blk.extend(b"\x00" * (len(self.seqarcs) * 8))
        for i, sa in enumerate(self.seqarcs):
            if sa is not None:
                if sa.name:
                    patches.append((sa_entry_start + i * 8, intern_str(sa.name)))
                if sa.sub_names:
                    sub_off = len(blk)
                    struct.pack_into("<I", blk, sa_entry_start + i * 8 + 4, sub_off)
                    blk.extend(struct.pack("<I", len(sa.sub_names)))
                    for sn in sa.sub_names:
                        sp_off = len(blk)
                        blk.extend(b"\x00\x00\x00\x00")
                        if sn:
                            patches.append((sp_off, intern_str(sn)))

        # 2: BANK
        write_simple_table(2, [r.name if r else "" for r in self.banks])
        # 3: WAVEARC
        write_simple_table(3, [r.name if r else "" for r in self.wavearcs])
        # 4: PLAYER
        write_simple_table(4, self.player_names)
        # 5: GROUP
        write_simple_table(5, self.group_names)
        # 6: PLAYER2
        write_simple_table(6, self.player2_names)
        # 7: STRM
        write_simple_table(7, [r.name if r else "" for r in self.strms])

        pool_base = len(blk)
        blk.extend(str_pool)
        for p_off, s_rel in patches:
            struct.pack_into("<I", blk, p_off, pool_base + s_rel)

        while len(blk) % 4:
            blk.append(0)
        struct.pack_into("<I", blk, 4, len(blk))
        return bytes(blk)

    def _build_info(self, pad_to_align_end_from: int = 0) -> bytes:
        blk = bytearray(0x40)
        blk[0:4] = b"INFO"

        def write_records(rec_idx: int, items: list, pack_fn) -> None:
            struct.pack_into("<I", blk, 8 + rec_idx * 4, len(blk))
            blk.extend(struct.pack("<I", len(items)))
            tbl_off = len(blk)
            blk.extend(b"\x00" * (len(items) * 4))
            for i, item in enumerate(items):
                if item is not None:
                    eoff = len(blk)
                    struct.pack_into("<I", blk, tbl_off + i * 4, eoff)
                    blk.extend(pack_fn(item))

        write_records(
            0,
            self.seqs,
            lambda r: struct.pack("<HHHBBBBH", r.file_id, r.unk, r.bank_id, r.vol, r.cpr, r.ppr, r.ply, r.pad),
        )
        write_records(1, self.seqarcs, lambda r: struct.pack("<HH", r.file_id, r.unk))
        write_records(
            2,
            self.banks,
            lambda r: struct.pack("<HH4H", r.file_id, r.unk, *r.wave_arcs),
        )
        write_records(3, self.wavearcs, lambda r: struct.pack("<HH", r.file_id, r.flags))
        write_records(4, self.players, lambda b: b)
        write_records(5, self.groups, lambda b: b)
        write_records(6, self.player2s, lambda b: b)
        write_records(
            7,
            self.strms,
            lambda r: struct.pack("<HHBBB5s", r.file_id, r.unk, r.vol, r.prio, r.ply, r.pad),
        )

        while len(blk) % 4:
            blk.append(0)
        while (pad_to_align_end_from + len(blk)) % 32 != 0:
            blk.append(0)
        struct.pack_into("<I", blk, 4, len(blk))
        return bytes(blk)

    def to_bytes(self) -> bytes:
        symb_blk = self._build_symb()
        symb_off = 0x40
        info_off = symb_off + len(symb_blk)
        info_blk = self._build_info(pad_to_align_end_from=info_off)

        fat_off = info_off + len(info_blk)
        assert fat_off % 32 == 0

        n_files = len(self.files)
        fat_sz = align_up(12 + n_files * 16, 32)
        file_off = fat_off + fat_sz
        assert file_off % 32 == 0

        # Build FILE block (32-byte header, each payload 32-byte aligned)
        file_blk = bytearray(32)
        file_blk[0:4] = b"FILE"
        struct.pack_into("<I", file_blk, 8, n_files)

        fat_blk = bytearray(fat_sz)
        fat_blk[0:4] = b"FAT "
        struct.pack_into("<II", fat_blk, 4, fat_sz, n_files)

        for fid, payload in enumerate(self.files):
            while (file_off + len(file_blk)) % 32 != 0:
                file_blk.append(0)
            abs_off = file_off + len(file_blk)
            file_blk.extend(payload)
            struct.pack_into("<4I", fat_blk, 12 + fid * 16, abs_off, len(payload), 0, 0)

        while len(file_blk) % 4:
            file_blk.append(0)
        struct.pack_into("<I", file_blk, 4, len(file_blk))

        total_sz = file_off + len(file_blk)
        hdr = bytearray(0x40)
        hdr[0:4] = b"SDAT"
        struct.pack_into("<HHIHH", hdr, 4, 0xFEFF, 0x0100, total_sz, 0x40, 4)
        struct.pack_into(
            "<8I",
            hdr,
            0x10,
            symb_off,
            len(symb_blk),
            info_off,
            len(info_blk),
            fat_off,
            len(fat_blk),
            file_off,
            len(file_blk),
        )
        return bytes(hdr) + symb_blk + info_blk + bytes(fat_blk) + bytes(file_blk)


# ---------------------------------------------------------------------------
# Sound-heap optimisation helpers (SBNK pruning, SWAR ADPCM downsampling)
# ---------------------------------------------------------------------------

IMA_INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8)
IMA_STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408,
    449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630,
    9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794,
    32767,
)


def get_ssar_used_programs(ssar_data: bytes) -> set[int]:
    doff, nseq = struct.unpack_from("<II", ssar_data, 0x18)
    valid = []
    for j in range(nseq):
        off = struct.unpack_from("<I", ssar_data, 0x20 + j * 12)[0]
        if off != 0xFFFFFFFF:
            valid.append((off, j))
    valid.sort()
    progs: set[int] = set()
    for idx, (off, _j) in enumerate(valid):
        end = valid[idx + 1][0] if idx + 1 < len(valid) else len(ssar_data) - doff
        seq = ssar_data[doff + off : doff + end]
        p = 0
        n = len(seq)
        while p < n:
            cmd = seq[p]
            p += 1
            if cmd < 0x80:
                p += 1
                while p < n and (seq[p] & 0x80):
                    p += 1
                p += 1
            elif cmd == 0x80:
                while p < n and (seq[p] & 0x80):
                    p += 1
                p += 1
            elif cmd == 0x81:
                val = 0
                while p < n:
                    b = seq[p]
                    p += 1
                    val = (val << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                progs.add(val)
            elif cmd == 0x93:
                p += 4
            elif cmd in (0x94, 0x95):
                p += 3
            elif cmd in (0xA0, 0xA1):
                p += 1
            elif cmd == 0xA2:
                pass
            elif 0xB0 <= cmd <= 0xBD:
                p += 3
            elif 0xC0 <= cmd <= 0xDF:
                p += 1
            elif 0xE0 <= cmd <= 0xE3:
                p += 2
            elif cmd == 0xF0:
                p += 1
            elif cmd in (0xFC, 0xFD):
                pass
            elif cmd == 0xFE:
                p += 2
            elif cmd == 0xFF:
                break
            else:
                break
    return progs


def sbnk_program_refs(sbnk: bytes, prog: int) -> set[tuple[int, int]]:
    """Return {(swar_slot, swav_id)} referenced by one SBNK program."""
    cnt = struct.unpack_from("<I", sbnk, 0x38)[0]
    if prog >= cnt:
        return set()
    rec = struct.unpack_from("<I", sbnk, 0x3C + prog * 4)[0]
    ft = rec & 0xFF
    off = (rec >> 8) & 0xFFFF
    res: set[tuple[int, int]] = set()
    if ft in (1, 2, 3, 4):
        swav, swar = struct.unpack_from("<HH", sbnk, off)
        res.add((swar, swav))
    elif ft == 16:
        lo, hi = sbnk[off], sbnk[off + 1]
        q = off + 2
        for _ in range(hi - lo + 1):
            if sbnk[q] in (1, 2, 3, 4):
                swav, swar = struct.unpack_from("<HH", sbnk, q + 2)
                res.add((swar, swav))
            q += 12
    elif ft == 17:
        regs = [b for b in sbnk[off : off + 8] if b != 0]
        q = off + 8
        for _ in range(len(regs)):
            if sbnk[q] in (1, 2, 3, 4):
                swav, swar = struct.unpack_from("<HH", sbnk, q + 2)
                res.add((swar, swav))
            q += 12
    return res


def prune_sbnk_unused_programs(sbnk_data: bytes, used_progs: set[int]) -> tuple[bytes, set[int]]:
    if sbnk_data[:4] != b"SBNK":
        raise ValueError("Not an SBNK")
    buf = bytearray(sbnk_data)
    cnt = struct.unpack_from("<I", buf, 0x38)[0]
    slots: set[int] = set()
    for i in range(cnt):
        if i not in used_progs:
            struct.pack_into("<I", buf, 0x3C + i * 4, 0)
        else:
            for swar, _swav in sbnk_program_refs(sbnk_data, i):
                slots.add(swar)
    return bytes(buf), slots


def _ima_decode(entry: bytes, nlen: int) -> list[int]:
    pcm, idx, _ = struct.unpack_from("<hBB", entry, 12)
    idx = max(0, min(88, idx))
    samples = [pcm]
    for b in entry[16 : 16 + nlen * 4]:
        for nib in (b & 0xF, (b >> 4) & 0xF):
            step = IMA_STEP_TABLE[idx]
            diff = step >> 3
            if nib & 1:
                diff += step >> 2
            if nib & 2:
                diff += step >> 1
            if nib & 4:
                diff += step
            pcm = pcm - diff if nib & 8 else pcm + diff
            pcm = max(-32768, min(32767, pcm))
            idx = max(0, min(88, idx + IMA_INDEX_TABLE[nib & 7]))
            samples.append(pcm)
    return samples


def _ima_encode(samples: list[int]) -> tuple[bytes, bytes]:
    pcm = max(-32768, min(32767, samples[0]))
    idx = 0
    if len(samples) > 1:
        d = abs(samples[1] - samples[0])
        while idx < 88 and IMA_STEP_TABLE[idx] < d:
            idx += 1
        idx = max(0, idx - 4)
    hdr = struct.pack("<hBB", pcm, idx, 0)
    nibs = []
    for s in samples[1:]:
        step = IMA_STEP_TABLE[idx]
        diff = s - pcm
        nib = 0
        if diff < 0:
            nib = 8
            diff = -diff
        if diff >= step:
            nib |= 4
            diff -= step
        if diff >= step >> 1:
            nib |= 2
            diff -= step >> 1
        if diff >= step >> 2:
            nib |= 1
        d = step >> 3
        if nib & 1:
            d += step >> 2
        if nib & 2:
            d += step >> 1
        if nib & 4:
            d += step
        pcm = pcm - d if nib & 8 else pcm + d
        pcm = max(-32768, min(32767, pcm))
        idx = max(0, min(88, idx + IMA_INDEX_TABLE[nib & 7]))
        nibs.append(nib)
    out = bytearray()
    for i in range(0, len(nibs), 2):
        out.append(nibs[i] | (nibs[i + 1] << 4))
    return hdr, bytes(out)


def downsample_swar_adpcm(swar_data: bytes, max_rate: int = 16000) -> bytes:
    if swar_data[:4] != b"SWAR":
        raise ValueError("Not a SWAR")
    nwav = struct.unpack_from("<I", swar_data, 0x38)[0]
    offs = [struct.unpack_from("<I", swar_data, 0x3C + j * 4)[0] for j in range(nwav)]
    entries: list[bytes] = []
    for j in range(nwav):
        end = offs[j + 1] if j + 1 < nwav else len(swar_data)
        entry = swar_data[offs[j] : end]
        wt, lp, sr, _tm, _lpoff, nlen = struct.unpack_from("<BBHHHI", entry, 0)
        if wt == 2 and lp == 0 and sr > max_rate:
            samples = _ima_decode(entry, nlen)
            new_cnt = max(2, int(round(len(samples) * max_rate / sr)))
            res = []
            for k in range(new_cnt):
                pos = k * (len(samples) - 1) / (new_cnt - 1)
                i0 = int(pos)
                i1 = min(len(samples) - 1, i0 + 1)
                fr = pos - i0
                res.append(int(round(samples[i0] * (1 - fr) + samples[i1] * fr)))
            while (len(res) - 1) % 8:
                res.append(res[-1])
            hdr, body = _ima_encode(res)
            new_nlen = len(body) // 4
            entry = struct.pack("<BBHHHI", 2, 0, max_rate, 16756991 // max_rate, 1, new_nlen) + hdr + body
        while len(entry) % 4:
            entry += b"\x00"
        entries.append(entry)
    out = bytearray(swar_data[: 0x3C])
    struct.pack_into("<I", out, 0x38, nwav)
    pos = 0x3C + nwav * 4
    table = bytearray()
    blob = bytearray()
    for e in entries:
        table += struct.pack("<I", pos + len(blob))
        blob += e
    out += table + blob
    struct.pack_into("<I", out, 0x08, len(out))
    struct.pack_into("<I", out, 0x14, len(out) - 0x10)
    return bytes(out)


def restore_title_slide_se(s2: SdatArchive, s1: SdatArchive) -> None:
    """Append O1 WA[15] SWAV 11 & 12 to O2 WA[37] (WAVE_MENU_TITLE), populate BANK[33] prog 0, and repoint SA[15][0]."""
    sw1 = s1.files[s1.wavearcs[15].file_id]
    n1 = struct.unpack_from("<I", sw1, 0x38)[0]
    offs1 = [struct.unpack_from("<I", sw1, 0x3C + i * 4)[0] for i in range(n1)] + [len(sw1)]
    swav_11 = sw1[offs1[11] : offs1[12]]
    swav_12 = sw1[offs1[12] : offs1[13]]

    sw37 = s2.files[s2.wavearcs[37].file_id]
    assert sw37[:4] == b"SWAR"
    n37 = struct.unpack_from("<I", sw37, 0x38)[0]
    assert n37 == 2, f"Expected O2 WA[37] nwav == 2, got {n37}"
    offs37 = [struct.unpack_from("<I", sw37, 0x3C + i * 4)[0] for i in range(n37)] + [len(sw37)]
    entries = [sw37[offs37[i] : offs37[i + 1]] for i in range(n37)] + [swav_11, swav_12]
    padded_entries = []
    for e in entries:
        while len(e) % 4:
            e += b"\x00"
        padded_entries.append(e)

    n_new = len(padded_entries)
    pos = 0x3C + n_new * 4
    table = bytearray()
    blob = bytearray()
    for e in padded_entries:
        table += struct.pack("<I", pos + len(blob))
        blob += e
    new_swar = bytearray(sw37[:0x3C])
    struct.pack_into("<I", new_swar, 0x38, n_new)
    new_swar += table + blob
    struct.pack_into("<I", new_swar, 0x08, len(new_swar))
    struct.pack_into("<I", new_swar, 0x14, len(new_swar) - 0x10)
    s2.files[s2.wavearcs[37].file_id] = bytes(new_swar)

    sbnk33 = bytearray(s2.files[s2.banks[33].file_id])
    assert sbnk33[:4] == b"SBNK"
    assert struct.unpack_from("<I", sbnk33, 0x3C)[0] == 0, "Expected O2 SBNK[33] prog 0 empty"
    while len(sbnk33) % 4:
        sbnk33.append(0)
    rec_off = len(sbnk33)
    assert rec_off < 0x10000
    sbnk33.extend(bytes([59, 127, 0, 0, 0, 0, 0, 0]))
    sbnk33.extend(struct.pack("<BBHH", 1, 0, 2, 0) + bytes.fromhex("3b7f7f7f7d00"))
    sbnk33.extend(struct.pack("<BBHH", 1, 0, 3, 0) + bytes.fromhex("3c7f7f7f7d7f"))
    struct.pack_into("<I", sbnk33, 0x3C, 17 | (rec_off << 8))
    struct.pack_into("<I", sbnk33, 0x08, len(sbnk33))
    struct.pack_into("<I", sbnk33, 0x14, len(sbnk33) - 0x10)
    s2.files[s2.banks[33].file_id] = bytes(sbnk33)

    ssar15 = bytearray(s2.files[s2.seqarcs[15].file_id])
    assert ssar15[:4] == b"SSAR"
    assert struct.unpack_from("<H", ssar15, 0x20 + 0 * 12 + 4)[0] == 15
    struct.pack_into("<H", ssar15, 0x20 + 0 * 12 + 4, 33)
    s2.files[s2.seqarcs[15].file_id] = bytes(ssar15)


def restore_difficulty_select_voices(s2: SdatArchive, s1: SdatArchive) -> None:
    """Replace O2 difficulty-name voices (WA[35]/BANK[31]/SA[15][21..24,26..29]) with O1 character-name voices."""
    sw15 = s1.files[s1.wavearcs[15].file_id]
    n15 = struct.unpack_from("<I", sw15, 0x38)[0]
    offs15 = [struct.unpack_from("<I", sw15, 0x3C + i * 4)[0] for i in range(n15)] + [len(sw15)]
    picked: list[bytes] = []
    for wid in (1, 4, 3, 2):  # Easy, Normal, Hard, Expert character names
        e = sw15[offs15[wid] : offs15[wid + 1]]
        while len(e) % 4:
            e += b"\x00"
        picked.append(e)

    sw35 = s2.files[s2.wavearcs[35].file_id]
    assert sw35[:4] == b"SWAR"
    pos = 0x3C + len(picked) * 4
    table = bytearray()
    blob = bytearray()
    for e in picked:
        table += struct.pack("<I", pos + len(blob))
        blob += e
    new_sw35 = bytearray(sw35[:0x3C])
    struct.pack_into("<I", new_sw35, 0x38, len(picked))
    new_sw35 += table + blob
    struct.pack_into("<I", new_sw35, 0x08, len(new_sw35))
    struct.pack_into("<I", new_sw35, 0x14, len(new_sw35) - 0x10)
    s2.files[s2.wavearcs[35].file_id] = bytes(new_sw35)

    sbnk31 = bytearray(s2.files[s2.banks[31].file_id])
    assert sbnk31[:4] == b"SBNK"
    assert s2.banks[31].wave_arcs[:2] == [35, 15]
    for prog, new_swav in ((26, 0), (27, 1), (28, 2), (29, 3)):
        rec = struct.unpack_from("<I", sbnk31, 0x3C + prog * 4)[0]
        assert (rec & 0xFF) == 1
        off = (rec >> 8) & 0xFFFF
        assert struct.unpack_from("<H", sbnk31, off + 2)[0] == 0
        struct.pack_into("<H", sbnk31, off, new_swav)
    pruned31, slots31 = prune_sbnk_unused_programs(bytes(sbnk31), {25, 26, 27, 28, 29})
    assert slots31 == {0, 1}
    s2.files[s2.banks[31].file_id] = pruned31

    ssar15 = bytearray(s2.files[s2.seqarcs[15].file_id])
    assert ssar15[:4] == b"SSAR"
    data_off = struct.unpack_from("<I", ssar15, 0x18)[0]
    nseq = struct.unpack_from("<I", ssar15, 0x1C)[0]
    valid_rels = sorted(
        {
            r
            for r in (struct.unpack_from("<I", ssar15, 0x20 + j * 12)[0] for j in range(nseq))
            if r != 0xFFFFFFFF
        }
    )
    rel_to_end = {
        valid_rels[i]: (valid_rels[i + 1] if i + 1 < len(valid_rels) else len(ssar15) - data_off)
        for i in range(len(valid_rels))
    }

    diff_voice_specs = (
        (21, 26, 30),
        (22, 27, 0),
        (23, 28, 6),
        (24, 29, 18),
        (26, 26, 30),
        (27, 27, 0),
        (28, 28, 6),
        (29, 29, 18),
    )
    for idx, prog, wait in diff_voice_specs:
        rel, bnk = struct.unpack_from("<IH", ssar15, 0x20 + idx * 12)
        assert rel != 0xFFFFFFFF and bnk == 31
        slot_len = rel_to_end[rel] - rel
        t0 = bytes([0xFE, 0x02, 0x00, 0x93, 0x01]) + (rel + 16).to_bytes(3, "little") + bytes(
            [0x81, 25, 0xC1, 0x7F, 0x3C, 0x7F, 0x00, 0xFF]
        )
        t1 = (
            bytes([0x81, prog, 0xC1, 0x7F])
            + (bytes([0x80, wait]) if wait > 0 else b"")
            + bytes([0x3C, 0x7F, 0x00, 0xFF])
        )
        seq_bytes = t0 + t1
        assert len(seq_bytes) <= slot_len
        ssar15[data_off + rel : data_off + rel + slot_len] = seq_bytes + b"\x00" * (slot_len - len(seq_bytes))
    s2.files[s2.seqarcs[15].file_id] = bytes(ssar15)


def _ima_encode_strm_block(samples: list[int], pcm: int, idx: int) -> tuple[bytes, int, int]:
    """Encode one Nitro STRM IMA-ADPCM channel block (4-byte initial state + packed nibbles)."""
    hdr = struct.pack("<hBB", pcm, idx, 0)
    nibs: list[int] = []
    for s in samples:
        step = IMA_STEP_TABLE[idx]
        diff = s - pcm
        nib = 0
        if diff < 0:
            nib = 8
            diff = -diff
        if diff >= step:
            nib |= 4
            diff -= step
        if diff >= step >> 1:
            nib |= 2
            diff -= step >> 1
        if diff >= step >> 2:
            nib |= 1
        d = step >> 3
        if nib & 1:
            d += step >> 2
        if nib & 2:
            d += step >> 1
        if nib & 4:
            d += step
        pcm = pcm - d if nib & 8 else pcm + d
        pcm = max(-32768, min(32767, pcm))
        idx = max(0, min(88, idx + IMA_INDEX_TABLE[nib & 7]))
        nibs.append(nib)
    body = bytearray()
    for i in range(0, len(nibs), 2):
        body.append(nibs[i] | (nibs[i + 1] << 4))
    return hdr + bytes(body), pcm, idx


def encode_nitro_strm_adpcm(left: list[int], right: list[int], sample_rate: int = 15401) -> bytes:
    """Encode stereo PCM16 sample lists into a Nitro STRM (stereo IMA-ADPCM) binary."""
    assert len(left) == len(right) and len(left) > 0
    l_buf = list(left)
    r_buf = list(right)
    while len(l_buf) % 8 != 0:
        l_buf.append(0)
        r_buf.append(0)

    n_samples = len(l_buf)
    blk_samp = 1016
    blk_len = 512
    timer = 16756991 // (sample_rate * 32)
    n_blocks = (n_samples + blk_samp - 1) // blk_samp
    last_samp = n_samples - (n_blocks - 1) * blk_samp
    last_len = 4 + last_samp // 2

    pcm_l, idx_l = 0, 0
    pcm_r, idx_r = 0, 0
    data_payload = bytearray()
    for bi in range(n_blocks):
        st = bi * blk_samp
        en = min(n_samples, st + blk_samp)
        blk_l, pcm_l, idx_l = _ima_encode_strm_block(l_buf[st:en], pcm_l, idx_l)
        blk_r, pcm_r, idx_r = _ima_encode_strm_block(r_buf[st:en], pcm_r, idx_r)
        data_payload.extend(blk_l)
        data_payload.extend(blk_r)

    total_sz = 0x68 + len(data_payload)
    out = bytearray()
    out.extend(struct.pack("<4sHHIHH", b"STRM", 0xFEFF, 0x0100, total_sz, 0x0010, 2))
    out.extend(struct.pack("<4sI", b"HEAD", 0x50))
    out.extend(
        struct.pack(
            "<BBBBHHIIIIIIII",
            2,
            0,
            2,
            0,
            sample_rate,
            timer,
            0,
            n_samples,
            0x68,
            n_blocks,
            blk_len,
            blk_samp,
            last_len,
            last_samp,
        )
    )
    out.extend(b"\x00" * 32)
    out.extend(struct.pack("<4sI", b"DATA", 8 + len(data_payload)))
    out.extend(data_payload)
    return bytes(out)


def _remap_sbnk_slot0_swavs(sbnk_data: bytes, swav_remap: dict[int, int]) -> bytes:
    """Rewrite slot-0 SWAV indices inside an SBNK binary."""
    buf = bytearray(sbnk_data)
    cnt = struct.unpack_from("<I", buf, 0x38)[0]
    for pi in range(cnt):
        rec = struct.unpack_from("<I", buf, 0x3C + pi * 4)[0]
        ft = rec & 0xFF
        off = (rec >> 8) & 0xFFFF
        if ft in (1, 2, 3, 4):
            swav, swar = struct.unpack_from("<HH", buf, off)
            if swar == 0 and swav in swav_remap:
                struct.pack_into("<H", buf, off, swav_remap[swav])
        elif ft == 16:
            q = off + 2
            for _ in range(buf[off + 1] - buf[off] + 1):
                if buf[q] in (1, 2, 3, 4):
                    swav, swar = struct.unpack_from("<HH", buf, q + 2)
                    if swar == 0 and swav in swav_remap:
                        struct.pack_into("<H", buf, q + 2, swav_remap[swav])
                q += 12
        elif ft == 17:
            regs = [b for b in buf[off : off + 8] if b != 0]
            q = off + 8
            for _ in range(len(regs)):
                if buf[q] in (1, 2, 3, 4):
                    swav, swar = struct.unpack_from("<HH", buf, q + 2)
                    if swar == 0 and swav in swav_remap:
                        struct.pack_into("<H", buf, q + 2, swav_remap[swav])
                q += 12
    return bytes(buf)


def import_o1_tutorial_audio(s2: SdatArchive, s1: SdatArchive) -> list[tuple[int, int]]:
    """Import O1 tutorial cutscene SE (slot 100) and render O1 SEQ[0..7] into O2 STRM[2001..2006]."""
    # Part A: SEQARC[100], BANK[100], WA[100] (O1 WA[15] SWAVs 6,11,12 -> 0,1,2; O1 WA[59][2] OVMessage -> 3)
    sw15 = s1.files[s1.wavearcs[15].file_id]
    n15 = struct.unpack_from("<I", sw15, 0x38)[0]
    offs15 = [struct.unpack_from("<I", sw15, 0x3C + i * 4)[0] for i in range(n15)] + [len(sw15)]
    picked = []
    for wid in (6, 11, 12):
        entry = sw15[offs15[wid] : offs15[wid + 1]]
        while len(entry) % 4:
            entry += b"\x00"
        picked.append(entry)

    sw59 = s1.files[s1.wavearcs[59].file_id]
    n59 = struct.unpack_from("<I", sw59, 0x38)[0]
    offs59 = [struct.unpack_from("<I", sw59, 0x3C + i * 4)[0] for i in range(n59)] + [len(sw59)]
    ovmsg_swav = sw59[offs59[2] : offs59[3]]
    while len(ovmsg_swav) % 4:
        ovmsg_swav += b"\x00"
    picked.append(ovmsg_swav)

    pos = 0x3C + len(picked) * 4
    tbl = bytearray()
    blob = bytearray()
    for e in picked:
        tbl += struct.pack("<I", pos + len(blob))
        blob += e
    wa100 = bytearray(sw15[:0x3C])
    struct.pack_into("<I", wa100, 0x38, len(picked))
    wa100 += tbl + blob
    struct.pack_into("<I", wa100, 0x08, len(wa100))
    struct.pack_into("<I", wa100, 0x14, len(wa100) - 0x10)

    s2._ensure_len(s2.wavearcs, 100)
    wa100_fid = s2.add_or_replace_file(bytes(wa100))
    s2.wavearcs[100] = WaveArcRecord(file_id=wa100_fid, flags=0x0100, name="WAVE_MOV00_SE")

    s2.import_seqarc(100, s1, 100)
    ssar100 = bytearray(s2.files[s2.seqarcs[100].file_id])
    assert ssar100[:4] == b"SSAR"
    nseq100 = struct.unpack_from("<I", ssar100, 0x1C)[0]
    assert nseq100 > 14 and struct.unpack_from("<I", ssar100, 0x20 + 14 * 12)[0] == 0xFFFFFFFF
    data_off100 = struct.unpack_from("<I", ssar100, 0x18)[0]
    new_rel14 = len(ssar100) - data_off100
    ssar100.extend(bytes.fromhex("810e3c7f00ff"))
    while len(ssar100) % 4:
        ssar100.append(0)
    struct.pack_into("<IHBBBBH", ssar100, 0x20 + 14 * 12, new_rel14, 100, 127, 96, 64, 10, 0)
    struct.pack_into("<I", ssar100, 0x08, len(ssar100))
    struct.pack_into("<I", ssar100, 0x14, len(ssar100) - 0x10)
    s2.files[s2.seqarcs[100].file_id] = bytes(ssar100)

    s2.import_bank(100, s1, 100, wa_remap={15: 100}, prune_ssar=s1.files[s1.seqarcs[100].file_id])
    remapped100 = _remap_sbnk_slot0_swavs(s2.files[s2.banks[100].file_id], {6: 0, 11: 1, 12: 2})

    b100 = bytearray(remapped100)
    old_ninst = struct.unpack_from("<I", b100, 0x38)[0]
    assert old_ninst == 13
    new_ninst = 15
    delta = (new_ninst - old_ninst) * 4
    tbl_end = 0x3C + old_ninst * 4
    b100[tbl_end:tbl_end] = b"\x00" * delta
    struct.pack_into("<I", b100, 0x38, new_ninst)
    for pi in range(old_ninst):
        rec = struct.unpack_from("<I", b100, 0x3C + pi * 4)[0]
        if rec != 0:
            ft = rec & 0xFF
            off = (rec >> 8) & 0xFFFF
            struct.pack_into("<I", b100, 0x3C + pi * 4, ft | ((off + delta) << 8))
    inst14_off = len(b100)
    assert inst14_off < 0x10000
    b100.extend(struct.pack("<HHBBBBBB", 3, 0, 60, 127, 127, 127, 125, 64))
    while len(b100) % 4:
        b100.append(0)
    struct.pack_into("<I", b100, 0x3C + 14 * 4, 1 | (inst14_off << 8))
    struct.pack_into("<I", b100, 0x08, len(b100))
    struct.pack_into("<I", b100, 0x14, len(b100) - 0x10)
    s2.files[s2.banks[100].file_id] = bytes(b100)

    # Part B: Render O1 WA[50] + SEQ[0..7] -> O2 STRM[2001..2006] at 15401 Hz stereo IMA-ADPCM
    sw50 = s1.files[s1.wavearcs[50].file_id]
    n50 = struct.unpack_from("<I", sw50, 0x38)[0]
    offs50 = [struct.unpack_from("<I", sw50, 0x3C + i * 4)[0] for i in range(n50)] + [len(sw50)]
    decoded_50: list[list[int]] = []
    for i in range(n50):
        entry = sw50[offs50[i] : offs50[i + 1]]
        nlen = struct.unpack_from("<I", entry, 8)[0]
        decoded_50.append(_ima_decode(entry, nlen))

    stereo_progs = {
        1: (7, 8),
        2: (9, 10),
        4: (3, 4),
        5: (1, 2),
        7: (11, 12),
        8: (5, 6),
    }

    def render_segment(
        events: list[tuple[float, int, int | None, float | None]],
        total_units: float,
        target_sr: int = 15401,
    ) -> bytes:
        n_samp = int(round(total_units * target_sr / 60.0))
        while n_samp % 8 != 0:
            n_samp += 1
        buf_l = [0.0] * n_samp
        buf_r = [0.0] * n_samp
        base_step = 22050.0 / target_sr

        for start_u, prog, note, dur_u in events:
            start_idx = int(round(start_u * target_sr / 60.0))
            if prog in stereo_progs:
                sl, sr = decoded_50[stereo_progs[prog][0]], decoded_50[stereo_progs[prog][1]]
                max_i = min(n_samp - start_idx, int((len(sl) - 1) / base_step))
                i_begin = max(0, -start_idx)
                for i in range(i_begin, max_i):
                    pos = i * base_step
                    p0 = int(pos)
                    fr = pos - p0
                    p1 = min(len(sl) - 1, p0 + 1)
                    buf_l[start_idx + i] += sl[p0] * (1.0 - fr) + sl[p1] * fr
                    buf_r[start_idx + i] += sr[p0] * (1.0 - fr) + sr[p1] * fr
            elif prog == 3:
                sm = decoded_50[0]
                max_i = min(n_samp - start_idx, int((len(sm) - 1) / base_step))
                i_begin = max(0, -start_idx)
                for i in range(i_begin, max_i):
                    pos = i * base_step
                    p0 = int(pos)
                    fr = pos - p0
                    p1 = min(len(sm) - 1, p0 + 1)
                    val = (sm[p0] * (1.0 - fr) + sm[p1] * fr) * 0.75
                    buf_l[start_idx + i] += val
                    buf_r[start_idx + i] += val
            elif prog == 6 and note is not None and dur_u is not None:
                if note <= 58:
                    sm, base_note = decoded_50[14], 56
                else:
                    sm, base_note = decoded_50[13], 61
                step = base_step * (2.0 ** ((note - base_note) / 12.0))
                dur_samp = int(round(dur_u * target_sr / 60.0))
                max_i = min(n_samp - start_idx, dur_samp, int((len(sm) - 1) / step))
                i_begin = max(0, -start_idx)
                fade_len = min(150, max(1, max_i // 4))
                for i in range(i_begin, max_i):
                    pos = i * step
                    p0 = int(pos)
                    fr = pos - p0
                    p1 = min(len(sm) - 1, p0 + 1)
                    env = 1.0 if i < max_i - fade_len else (max_i - i) / fade_len
                    val = (sm[p0] * (1.0 - fr) + sm[p1] * fr) * env
                    buf_l[start_idx + i] += val * 0.55
                    buf_r[start_idx + i] += val * 0.85

        peak = max(max(abs(x) for x in buf_l), max(abs(x) for x in buf_r), 1.0)
        scale = min(1.0, 29500.0 / peak)
        left_i = [max(-32767, min(32767, int(round(x * scale)))) for x in buf_l]
        right_i = [max(-32767, min(32767, int(round(x * scale)))) for x in buf_r]
        return encode_nitro_strm_adpcm(left_i, right_i, target_sr)

    dur_p6 = 47.0 * 200.0 / 384.0
    p6_notes = [61, 56, 61, 56, 61, 56, 58, 60] * 4
    seq7_events: list[tuple[float, int, int | None, float | None]] = [
        (-200.0, 4, None, None),
        (0.0, 1, None, None),
        (41.6667, 3, None, None),
        (175.0, 7, None, None),
    ]
    for bar_t in range(1000, 3400, 200):
        seq7_events.append((float(bar_t), 4, None, None))
    for k, nt in enumerate(p6_notes):
        seq7_events.append((1800.0 + k * 25.0, 6, nt, dur_p6))
    seq7_events.extend(
        [
            (2575.0, 5, None, None),
            (3400.0, 1, None, None),
            (3575.0, 7, None, None),
            (4400.0, 8, None, None),
        ]
    )

    segments: dict[int, tuple[list[tuple[float, int, int | None, float | None]], float]] = {
        2001: ([(0.0, 4, None, None)], 200.0),
        2002: ([(-200.0, 4, None, None), (0.0, 4, None, None)], 200.0),
        2003: ([(-200.0, 4, None, None), (0.0, 1, None, None), (200.0, 4, None, None)], 400.0),
        2004: ([(-200.0, 4, None, None), (0.0, 2, None, None), (200.0, 4, None, None)], 400.0),
        2005: (
            [
                (-200.0, 4, None, None),
                (0.0, 1, None, None),
                (175.0, 5, None, None),
                (200.0, 4, None, None),
                (400.0, 4, None, None),
                (600.0, 4, None, None),
                (800.0, 4, None, None),
            ],
            1000.0,
        ),
        2006: (seq7_events, 5400.0),
    }

    for strm_id, (evs, dur_u) in segments.items():
        blob_strm = render_segment(evs, dur_u)
        rec = s2.strms[strm_id]
        assert rec is not None, f"Missing O2 STRM[{strm_id}]"
        rec.file_id = s2.add_or_replace_file(blob_strm, rec.file_id)

    silent_blob = s2.files[s2.strms[2000].file_id]
    for strm_id in range(2007, 2014):
        rec = s2.strms[strm_id]
        if rec is not None:
            rec.file_id = s2.add_or_replace_file(silent_blob, rec.file_id)

    tut_strms: list[tuple[int, int]] = [
        (0, 2001), (200, 2002), (400, 2002), (600, 2002), (800, 2002),
        (1000, 2003), (1400, 2002), (1600, 2002), (1800, 2002), (2000, 2002), (2200, 2002), (2400, 2002), (2600, 2002),
        (2800, 2001),
    ]
    for t in range(3000, 5000, 200):
        tut_strms.append((t, 2002))
    tut_strms.append((5000, 2005))
    tut_strms.append((6000, 2001))
    for t in range(6200, 8400, 200):
        tut_strms.append((t, 2002))
    tut_strms.extend([(8400, 2004), (8800, 2002), (9000, 2002), (9200, 2002)])
    tut_strms.append((9400, 2001))
    for t in range(9600, 10800, 200):
        tut_strms.append((t, 2002))
    tut_strms.append((10800, 2005))
    tut_strms.append((11800, 2001))
    for t in range(12000, 13200, 200):
        tut_strms.append((t, 2002))
    tut_strms.append((13200, 2005))
    tut_strms.append((14200, 2001))
    for t in range(14400, 15400, 200):
        tut_strms.append((t, 2002))
    tut_strms.extend([(15400, 2004), (15800, 2002), (16000, 2002), (16200, 2002)])
    tut_strms.extend([(16400, 2001), (16600, 2002), (16800, 2002), (17000, 2002), (17200, 2006)])
    return tut_strms
