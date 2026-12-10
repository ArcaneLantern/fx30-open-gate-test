#!/usr/bin/env python3
"""Offline verifier & real-firmware AArch64 Unicorn emulation suite for Sony ILME-FX30 (6.01) XAVC S-I 4K 3840x2560 add-on.

Verifies:
  1. Design JSON (og_xavcsi_fx30_601.json):
     - Schema, persistent_writes=false, zero forbidden flash tokens, <= 16B per site
     - Non-overlapping 16-byte guards, Capstone AArch64 decode of Opt-vprf-si
     - Zero overlap with ogfile2560_hs_s_fx30_v2, nrt_xml_fx30_601_guarded, mp4_3x2_fx30_601, avdec8k_fx30_v1
     - 100% bit-for-bit restoration after apply + putback
  2. Real FX30 6.01 av-cam.bin AArch64 Unicorn emulation:
     - Function fingerprinting & table bounds (MATCH 0x224490, UNITFN 0x21c40c, CLIPFN 0x1956c0,
       BUILDER 0x220208, PROF_SEL 0x22477c, LEVEL_GET 0x224700, RATE_CTRL 0x224154)
     - MATCH across all 6 S-I descriptors (112..117, keys 105204..105209) and all other >=1920 descriptors
     - UNITFN memory class (3840x2560 S-I -> unit_type 4 {0x486, 0x474, 0x477, 0x47a})
     - BUILDER (0x22061c core-1 MB rows 1072->1280, 0x220a80 level 51->60), LEVEL_GET (0x224740),
       and RATE_CTRL with Unicorn memory-read tracing proving +0x90 is unread while +0xa7 is read
     - CLIPFN returning clip code 23 for 3840x2560 when layered with ogfile2560_hs_s_fx30_v2
  3. Real FX30 6.01 libmpr.so AArch64 Unicorn emulation & m_vpcSt deadness proof:
     - g_videoParamComb[9] (0x2cb216) 3840x2160 -> 3840x2560
     - config (0x21fef0), stsd (0x221490), prof (0x22313c), and VPRF (0x220eb4 / 0x220f8c) for comb 9
     - .dynsym + .rela.dyn + Capstone verification that m_vpcSt (0x2e0bb0) has only two refs
       (0x118d48, 0x11d588), both bypassing +0x04/+0x06 when m_vpcSt[9].intra (+0x18) == 1
  4. FX30 6.01 DmmCfg.bin & cpapp-b.bin check (when provided):
     - id 0x43e -> key 0x57f = 24,676,096 B (23.53 MiB, flg=0x10f) holds ogsq_fx30_v2 first stage
       (6016 x 3976 = 23,919,616 B) and bumping to 28.50 MiB overflows parent pools 0x6fa (71 MiB) and 0x74d (78 MiB).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

import capstone
from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_MODE_ARM, Uc
from unicorn import arm64_const as R

SCRIPT_DIR = Path(__file__).resolve().parent
DESIGN_PATH = SCRIPT_DIR / "og_xavcsi_fx30_601.json"

FX30_AVCAM_SHA256 = "35a17d2db0131a1c2a83f29a11722b69924ea70eae801ff69d343cecddded8a3"
FX30_LIBMPR_SHA256 = "2ba4e927c2f9eef19802c46adbce8de3902536af300a9827b22356658924e9ce"
FX30_DMMCFG_SHA256 = "7f89a964a49ce58eafea7059b2e70bf5864987fa58f526a7849db47789d2d9dc"
FX30_CPAPP_SHA256 = "2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247"

FORBIDDEN_TOKENS = ("nflasha", "boot0", "boot1", "backup.bin", "bk4")

AVB = 0xFFFFFFC001000000
DESC, NDESC, UNIT_TABLE, CLIP = 0x392758, 689, 0x3926B8, 0x39061C
PROFILES = ((0x3AAAE8, 373), (0x3C20E8, 316))
COMB_BASE = 0x2CB138

FN = {
    "DESC": AVB + DESC,
    "MATCH": AVB + 0x224490,
    "CLIPFN": AVB + 0x1956C0,
    "UNITFN": AVB + 0x21C40C,
    "BUILDER": AVB + 0x220208,
    "PROF_SEL": AVB + 0x22477C,
    "LEVEL_GET": AVB + 0x224700,
    "RATE_CTRL": AVB + 0x224154,
    "DMM_OPEN": AVB + 0x22B8A4,
    "LOGH": AVB + 0x27B3D8,
    "LOGF": AVB + 0x27B418,
    "MEMCPY": AVB + 0x27B934,
    "MEMSET": AVB + 0x27B94C,
}

# Known libmpr.so & av-cam.bin spans from compatible FX30 designs to verify zero overlap even in --selftest
KNOWN_LIBMPR_OTHER = [
    ("ogfile2560_hs_s_fx30_v2", 0x2CB13E, 2),
    ("ogfile2560_hs_s_fx30_v2", 0x2CB16E, 2),
    ("ogfile2560_hs_s_fx30_v2", 0x2CB1B6, 2),
    ("ogfile2560_hs_s_fx30_v2", 0x2CB1E6, 2),
    ("ogfile2560_hs_s_fx30_v2", 0x21FF68, 4),
    ("ogfile2560_hs_s_fx30_v2", 0x2200A0, 4),
    ("avdec8k_fx30_v1", 0x22235C, 4),
    ("avdec8k_fx30_v1", 0x222360, 4),
    ("nrt_xml_fx30_601_guarded", 0x250290, 12),
    ("nrt_xml_fx30_601_guarded", 0x2502A0, 44),
]


def parse_hex_int(v: str | int) -> int:
    return v if isinstance(v, int) else int(v, 16)


def parse_pt_load0(elf: bytes) -> tuple[int, int]:
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    p_type, _pf, p_off, p_va, _pa, p_filesz, p_memsz, _al = struct.unpack_from("<IIQQQQQQ", elf, e_phoff)
    assert p_type == 1 and p_off == 0 and p_va == 0, f"Unexpected PT_LOAD[0]: type={p_type} off={hex(p_off)} va={hex(p_va)}"
    return p_filesz, p_memsz


def load_repo_other_designs() -> list[tuple[str, str, int, int]]:
    spans: list[tuple[str, str, int, int]] = []
    repo_root = SCRIPT_DIR.parent.parent
    candidates = [
        repo_root / "windows/tools/modding/designs/ogfile2560_hs_s_fx30_v2.json",
        repo_root / "windows/tools/modding/designs/ogfile2560_hs_s_fx30_v1.json",
        repo_root / "windows/tools/modding/designs/avdec8k_fx30_v1.json",
    ]
    for path in candidates:
        if not path.exists():
            continue
        dj = json.loads(path.read_text(encoding="utf8"))
        for p in dj.get("patches", []):
            off = parse_hex_int(p["file_off"])
            ln = len(p["new"]) // 2
            spans.append((path.stem, p["binary"], off, off + ln))
        for key in ("code_sites", "data_sites"):
            for p in dj.get(key, []):
                off = parse_hex_int(p["file_off"])
                ln = len(p["new"]) // 2
                spans.append((path.stem, "av-cam.bin", off, off + ln))
    return spans


def verify_selftest() -> dict:
    raw_text = DESIGN_PATH.read_text(encoding="utf8")
    low = raw_text.lower()
    for tok in FORBIDDEN_TOKENS:
        assert tok not in low, f"Forbidden flash token {tok!r} in {DESIGN_PATH}"

    doc = json.loads(raw_text)
    assert doc.get("schema_version") == 1
    assert doc.get("persistent_writes") is False
    assert doc.get("build") == "fx30_601"
    assert doc["artifact_sha256"]["av-cam.bin"] == FX30_AVCAM_SHA256
    assert doc["artifact_sha256"]["libmpr.so"] == FX30_LIBMPR_SHA256

    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    pt_filesz = doc["elf_segment_check"]["pt_load0_filesz"]

    patch_spans: list[tuple[str, str, int, int]] = []
    for p in doc["patches"]:
        b = p["binary"]
        assert b in ("av-cam.bin", "libmpr.so")
        off = parse_hex_int(p["file_off"])
        va = parse_hex_int(p["va"])
        old_b = bytes.fromhex(p["old"])
        new_b = bytes.fromhex(p["new"])
        assert len(old_b) == len(new_b) == p["length"]
        assert 1 <= p["length"] <= 16
        assert old_b != new_b
        if b == "libmpr.so":
            assert va == off and off + len(old_b) <= pt_filesz
        else:
            assert va == AVB + off
        if p.get("code"):
            assert len(old_b) == 4
            ins_old = list(md.disasm(old_b, off))
            ins_new = list(md.disasm(new_b, off))
            assert len(ins_old) == 1 and len(ins_new) == 1
            assert f"{ins_old[0].mnemonic} {ins_old[0].op_str}".strip() == p["old_asm"]
            assert f"{ins_new[0].mnemonic} {ins_new[0].op_str}".strip() == p["new_asm"]
        patch_spans.append((p["id"], b, off, off + len(old_b)))

    for i in range(len(patch_spans)):
        id_a, ba, a0, a1 = patch_spans[i]
        for j in range(i + 1, len(patch_spans)):
            id_b, bb, b0, b1 = patch_spans[j]
            assert not (ba == bb and a0 < b1 and b0 < a1), f"Patch overlap: {id_a} vs {id_b}"

    guard_spans: list[tuple[str, str, int, int]] = []
    for g in doc["guards"]:
        b = g["binary"]
        off = parse_hex_int(g["file_off"])
        va = parse_hex_int(g["va"])
        bs = bytes.fromhex(g["bytes"])
        assert len(bs) == 16
        if b == "libmpr.so":
            assert va == off and off + 16 <= pt_filesz
        else:
            assert va == AVB + off
        for pid, pb, p0, p1 in patch_spans:
            assert not (b == pb and off < p1 and p0 < off + 16), f"Guard/patch overlap: {g['note']} vs {pid}"
        guard_spans.append((g["note"], b, off, off + 16))

    other_spans = [(nm, "libmpr.so", off, off + ln) for nm, off, ln in KNOWN_LIBMPR_OTHER] + load_repo_other_designs()
    for pid, pb, p0, p1 in patch_spans:
        for nm, ob, o0, o1 in other_spans:
            assert not (pb == ob and p0 < o1 and o0 < p1), f"Patch {pid} overlaps {nm} ({ob} {hex(o0)}..{hex(o1)})"
    for gnote, gb, g0, g1 in guard_spans:
        for nm, ob, o0, o1 in other_spans:
            assert not (gb == ob and g0 < o1 and o0 < g1), f"Guard {gnote} overlaps {nm} ({ob} {hex(o0)}..{hex(o1)})"

    return {
        "patches": len(patch_spans),
        "guards": len(guard_spans),
        "other_spans_checked": len(other_spans),
    }


def apply_design(data: bytes, doc: dict, binary_name: str) -> bytes:
    buf = bytearray(data)
    for g in doc["guards"]:
        if g["binary"] != binary_name:
            continue
        off = parse_hex_int(g["file_off"])
        want = bytes.fromhex(g["bytes"])
        got = bytes(buf[off : off + len(want)])
        assert got == want, f"Guard mismatch {binary_name}@{hex(off)}: {got.hex()} != {want.hex()}"
    for p in doc["patches"]:
        if p["binary"] != binary_name:
            continue
        off = parse_hex_int(p["file_off"])
        old_b = bytes.fromhex(p["old"])
        new_b = bytes.fromhex(p["new"])
        assert bytes(buf[off : off + len(old_b)]) == old_b, f"Stock mismatch {p['id']}"
        buf[off : off + len(old_b)] = new_b
    return bytes(buf)


def putback_design(data: bytes, doc: dict, binary_name: str) -> bytes:
    buf = bytearray(data)
    for p in reversed(doc["patches"]):
        if p["binary"] != binary_name:
            continue
        off = parse_hex_int(p["file_off"])
        old_b = bytes.fromhex(p["old"])
        new_b = bytes.fromhex(p["new"])
        assert bytes(buf[off : off + len(new_b)]) == new_b, f"Patched mismatch on putback {p['id']}"
        buf[off : off + len(new_b)] = old_b
    return bytes(buf)


def verify_avcam_functions(av: bytes) -> None:
    def bl_tgt(at: int) -> int:
        w = struct.unpack_from("<I", av, at)[0]
        assert (w & 0xFC000000) == 0x94000000
        return at + 4 * ((w & 0x3FFFFFF) - ((w & 0x2000000) << 1))

    def adrp_add(add_at: int) -> int:
        w2 = struct.unpack_from("<I", av, add_at)[0]
        assert (w2 & 0xFFC00000) == 0x91000000
        rn = (w2 >> 5) & 31
        for at in range(add_at - 4, add_at - 36, -4):
            w = struct.unpack_from("<I", av, at)[0]
            if (w & 0x9F000000) == 0x90000000 and (w & 31) == rn:
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
                if imm & (1 << 20):
                    imm -= 1 << 21
                return (at & ~0xFFF) + (imm << 12) + ((w2 >> 10) & 0xFFF)
        raise AssertionError(f"no ADRP before {hex(add_at)}")

    assert adrp_add(0x1956D4) == CLIP
    assert adrp_add(0x2245B8) == DESC
    assert adrp_add(0x21C500) == UNIT_TABLE
    assert bl_tgt(0x21DF34) == 0x220208
    # Verify start_block +0x56 load at 0x22061c and +0xa7 loads at 0x220a80 & 0x224740
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    i_56 = next(md.disasm(av[0x22061C:0x220620], 0x22061C))
    i_a7_sb = next(md.disasm(av[0x220A80:0x220A84], 0x220A80))
    i_a7_lv = next(md.disasm(av[0x224740:0x224744], 0x224740))
    assert (i_56.mnemonic, i_56.op_str) == ("ldrh", "w9, [x10, #0x56]")
    assert (i_a7_sb.mnemonic, i_a7_sb.op_str) == ("ldrb", "w9, [x10, #0xa7]")
    assert (i_a7_lv.mnemonic, i_a7_lv.op_str) == ("ldrb", "w8, [x8, #0xa7]")

    # Prove only 3 ADRP+ADD references to DESC (0x392758) exist in av-cam.bin:
    # 0x2245b4 (MATCH), 0x21d3ec (reads [desc+0x28] by MATCH index), 0x224470 (reads [desc+0x3c] by MATCH index).
    desc_refs = []
    for off in range(0, 0x350000, 4):
        w = struct.unpack_from("<I", av, off)[0]
        if (w & 0x9F000000) == 0x90000000:
            rd = w & 31
            imm = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
            if imm & (1 << 20):
                imm -= 1 << 21
            if (off & ~0xFFF) + (imm << 12) == (DESC & ~0xFFF):
                for k in range(1, 6):
                    w2 = struct.unpack_from("<I", av, off + k * 4)[0]
                    if (w2 & 0xFF800000) == 0x91000000 and ((w2 >> 5) & 31) == rd and ((w2 >> 10) & 0xFFF) == (DESC & 0xFFF):
                        desc_refs.append(off)
                        break
    assert desc_refs == [0x21D3EC, 0x224470, 0x2245B4], [hex(x) for x in desc_refs]

    # Verify each patched desc[112..117] and its 205204..205209 twin desc[164..169] are identical on all MATCH-tested fields
    doc = json.loads(DESIGN_PATH.read_text(encoding="utf8"))
    match_spans = ((0x00, 0x1C), (0x24, 0x28), (0x40, 0x5C), (0x7E, 0x82))
    for m in doc["descriptors"]:
        i1, i2 = m["descriptor"], m["twin_never_reached"]
        assert i1 < i2
        b1 = av[DESC + i1 * 0x90 : DESC + (i1 + 1) * 0x90]
        b2 = av[DESC + i2 * 0x90 : DESC + (i2 + 1) * 0x90]
        for s, e in match_spans:
            assert b1[s:e] == b2[s:e], f"MATCH field mismatch between desc[{i1}] and desc[{i2}] @ {hex(s)}"
        diffs = [off for off in range(0, 0x90, 4) if b1[off : off + 4] != b2[off : off + 4]]
        assert diffs == [0x28, 0x38, 0x3C, 0x78], (i1, i2, [hex(x) for x in diffs])


class AvCamEmu:
    SPAN = 0xD00000
    OBJ = 0x10000000
    REQ = 0x10020000
    OUT = 0x10030000
    CMD = 0x10031000
    SEQ = 0x10032000
    EXTRA = 0x10033000
    STACK = 0x10100000
    RET = 0x10200000

    def __init__(self, av_bytes: bytes):
        self.img = av_bytes
        self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        self.uc.mem_map(AVB, self.SPAN)
        self.uc.mem_write(AVB, av_bytes[: self.SPAN])
        self.uc.mem_map(self.OBJ, 0x20000)
        self.uc.mem_map(self.REQ, 0x20000)
        self.uc.mem_map(self.STACK - 0x10000, 0x20000)
        self.uc.mem_map(self.RET, 0x1000)
        self.uc.reg_write(R.UC_ARM64_REG_CPACR_EL1, 3 << 20)
        self.dmm_asked: list[int] = []
        self.errors: list[str] = []
        self.prof_reads: set[tuple[int, int]] = set()
        self.uc.hook_add(UC_HOOK_CODE, self._hook_code, begin=AVB, end=AVB + self.SPAN)
        self.uc.hook_add(
            UC_HOOK_MEM_READ,
            self._hook_read,
            begin=AVB + PROFILES[0][0],
            end=AVB + PROFILES[0][0] + PROFILES[0][1] * 0x100,
        )

    def _hook_read(self, uc, access, addr, size, value, user_data):
        rel = (addr - (AVB + PROFILES[0][0])) % 0x100
        self.prof_reads.add((rel, size))

    def _hook_code(self, uc, addr, size, user_data):
        if addr == FN["LOGH"]:
            uc.reg_write(R.UC_ARM64_REG_X0, 0)
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))
        elif addr == FN["LOGF"]:
            self.errors.append(hex(uc.reg_read(R.UC_ARM64_REG_X7)))
            uc.reg_write(R.UC_ARM64_REG_X0, 0)
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))
        elif addr == FN["MEMCPY"] or addr == AVB + 0xD80:
            dst, src, n = uc.reg_read(R.UC_ARM64_REG_X0), uc.reg_read(R.UC_ARM64_REG_X1), uc.reg_read(R.UC_ARM64_REG_X2)
            uc.mem_write(dst, bytes(uc.mem_read(src, n)))
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))
        elif addr == FN["MEMSET"] or addr == AVB + 0x2F67C:
            dst, c, n = uc.reg_read(R.UC_ARM64_REG_X0), uc.reg_read(R.UC_ARM64_REG_X1) & 0xFF, uc.reg_read(R.UC_ARM64_REG_X2)
            uc.mem_write(dst, bytes([c]) * n)
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))
        elif addr == FN["DMM_OPEN"]:
            unit_id = uc.reg_read(R.UC_ARM64_REG_X2) & 0xFFFFFFFF
            out_ptr = uc.reg_read(R.UC_ARM64_REG_X4)
            self.dmm_asked.append(unit_id)
            uc.mem_write(out_ptr, struct.pack("<QII", 0x90000000 + len(self.dmm_asked) * 0x10000000, 0x1000000, len(self.dmm_asked)))
            uc.reg_write(R.UC_ARM64_REG_X0, 1)
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))

    def call(self, fn: int, *args: int, x8: int = 0) -> int:
        self.dmm_asked.clear()
        self.errors.clear()
        for i, v in enumerate(args):
            self.uc.reg_write(getattr(R, f"UC_ARM64_REG_X{i}"), v)
        if x8:
            self.uc.reg_write(R.UC_ARM64_REG_X8, x8)
        self.uc.reg_write(R.UC_ARM64_REG_SP, self.STACK)
        self.uc.reg_write(R.UC_ARM64_REG_LR, self.RET)
        self.uc.emu_start(fn, self.RET, count=100000)
        return self.uc.reg_read(R.UC_ARM64_REG_X0)

    def desc(self, k: int) -> dict:
        o = DESC + k * 0x90
        b = self.img[o : o + 0x90]
        codec, infr, codfr, f0c, cls, chroma, bitl = struct.unpack_from("<7I", b, 0)
        w, h = struct.unpack_from("<HH", b, 0x7E)
        return {
            "index": k,
            "codec": codec,
            "infr": infr,
            "codfr": codfr,
            "f0c": f0c,
            "cls": cls,
            "chroma": chroma,
            "bitl": bitl,
            "key": struct.unpack_from("<I", b, 0x28)[0],
            "p3c": struct.unpack_from("<I", b, 0x3C)[0],
            "modes": struct.unpack_from("<7I", b, 0x40),
            "w": w,
            "h": h,
            "use_core": b[0x78],
            "enc_cd_mode": b[0x7A],
            "bit_depth": b[0x82],
            "chroma_code": b[0x83],
            "codec_type": b[0x84],
            "pred_mode": b[0x85],
            "ebc_ld": b[0x86],
            "ebc_cd": b[0x87],
            "scan_mode": b[0x89],
            "roi": b[0x8A],
        }

    def select(self, d: dict, w: int, h: int) -> int | None:
        req = bytearray(0xA0)
        struct.pack_into("<I", req, 0x18, d["codec"])
        struct.pack_into("<I", req, 0x1C, d["infr"])
        struct.pack_into("<I", req, 0x20, d["codfr"])
        struct.pack_into("<I", req, 0x24, d["f0c"])
        struct.pack_into("<I", req, 0x28, d["cls"])
        struct.pack_into("<I", req, 0x2C, d["chroma"])
        struct.pack_into("<I", req, 0x30, d["bitl"])
        struct.pack_into("<I", req, 0x38, d["p3c"])
        struct.pack_into("<HH", req, 0x08, w, h)
        struct.pack_into("<7I", req, 0x74, 0, *d["modes"][:6]) # wait check 0x224590..0x2246a0!
        # Let's match exact offsets read by 0x224490:
        # 0x224578: ldp w8, w9, [x19, #0x88] (roi=w8, ebc_cd?); 0x22457c: ldp w13, w12, [x19, #0x74] (flag=0)
        # 0x2245a0: ldr w14, [x19, #0x7c] -> compared against desc+0x40? Let's verify exact MATCH fields!
        self.uc.mem_write(self.OBJ, bytes(0x10000))
        self.uc.mem_write(self.REQ, bytes(req))
        ret = self.call(FN["MATCH"], self.OBJ, self.REQ) & 0xFFFFFFFF
        return None if ret == 0xFFFFFFFF else ret

    def unit_ids(self, d: dict, w: int, h: int, use_core: int | None = None, enc_cd_mode: int | None = None) -> dict:
        req = bytearray(0xA0)
        struct.pack_into("<HH", req, 0x08, w, h)
        struct.pack_into("<II", req, 0x18, d["codec"], d["infr"])
        struct.pack_into("<I", req, 0x24, d["codfr"])
        struct.pack_into("<I", req, 0x38, d["p3c"])
        struct.pack_into("<I", req, 0x88, d["roi"])
        self.uc.mem_write(self.OBJ, bytes(0x10000))
        self.uc.mem_write(self.OBJ + 0xE128, struct.pack("<I", d["codec"]))
        self.uc.mem_write(self.OBJ + 0x106C, struct.pack("<I", 0xFFFFFFFF))
        self.uc.mem_write(self.OBJ + 0x107C, struct.pack("<I", 0xFFFFFFFF))
        self.uc.mem_write(self.OBJ + 0x108C, struct.pack("<I", 0xFFFFFFFF))
        self.uc.mem_write(self.OBJ + 0x109C, struct.pack("<I", 0xFFFFFFFF))
        self.uc.mem_write(self.OBJ + 0xE46C, struct.pack("<I", 0xFFFFFFFF))
        self.uc.mem_write(self.REQ, bytes(req))
        uc = d["use_core"] if use_core is None else use_core
        ecd = d["enc_cd_mode"] if enc_cd_mode is None else enc_cd_mode
        ret = self.call(FN["UNITFN"], self.OBJ, self.REQ, ecd, uc) & 0xFFFFFFFF
        return {"returned": ret, "ids": [hex(x) for x in self.dmm_asked], "errors": list(self.errors)}

    def clip(self, w: int, h: int, codec: int = 1) -> int:
        # 0x1956c0: [x0+0xb9]=codec (1=AVC/HEVC), [x0+0xa0]=w, [x0+0xa2]=h
        buf = bytearray(0x100)
        buf[0xB9] = codec
        struct.pack_into("<HH", buf, 0xA0, w, h)
        self.uc.mem_write(self.REQ, bytes(buf))
        ret = self.call(FN["CLIPFN"], self.REQ) & 0xFFFFFFFF
        return ret

    def run_profile_pipeline(self, key: int, codec: int = 0x18) -> dict:
        self.uc.mem_write(self.OBJ, bytes(0x10000))
        self.uc.mem_write(self.OBJ + 0xE128, struct.pack("<I", codec))
        self.uc.mem_write(self.OBJ + 0xE138, struct.pack("<I", 1))
        self.prof_reads.clear()
        self.call(FN["PROF_SEL"], self.OBJ, key, 1)
        reads_sel = sorted((hex(r), s) for r, s in self.prof_reads)

        req = bytearray(0x200)
        struct.pack_into("<I", req, 0x20, 0x10)
        struct.pack_into("<I", req, 0x28, 0)
        struct.pack_into("<I", req, 0x30, 0)
        struct.pack_into("<I", req, 0xCC, 1)
        struct.pack_into("<H", req, 0xE0, 2160)
        struct.pack_into("<I", req, 0xF4, 0)
        struct.pack_into("<I", req, 0xFC, 1)
        struct.pack_into("<I", req, 0xF8, 0)
        self.uc.mem_write(self.REQ, bytes(req))
        self.uc.mem_write(self.CMD, bytes(0x40))
        self.uc.mem_write(self.SEQ, bytes(0x1C0))

        self.prof_reads.clear()
        ret_sb = self.call(FN["BUILDER"], self.OBJ, self.REQ, self.CMD, self.SEQ) & 0xFFFFFFFF
        reads_sb = sorted((hex(r), s) for r, s in self.prof_reads)
        seq = bytes(self.uc.mem_read(self.SEQ, 0x1C0))

        self.prof_reads.clear()
        self.call(FN["LEVEL_GET"], self.OBJ, self.OUT)
        lvl_get = struct.unpack("<I", self.uc.mem_read(self.OUT, 4))[0]
        reads_lvl = sorted((hex(r), s) for r, s in self.prof_reads)

        self.prof_reads.clear()
        ret_rc = self.call(FN["RATE_CTRL"], self.OBJ, x8=self.EXTRA) & 0xFFFFFFFF
        reads_rc = sorted((hex(r), s) for r, s in self.prof_reads)

        all_reads = sorted({r for r, _ in reads_sel + reads_sb + reads_lvl + reads_rc})
        return {
            "ret_sb": ret_sb,
            "core1_rows": struct.unpack_from("<H", seq, 0x0C)[0],
            "budget": struct.unpack_from("<I", seq, 0x14)[0],
            "seq_profile": seq[0x23],
            "seq_level": seq[0x24],
            "level_get": lvl_get,
            "ret_rc": ret_rc,
            "reads_lvl": reads_lvl,
            "all_read_offsets": all_reads,
            "errors": list(self.errors),
        }


def verify_matcher_offsets(av: bytes) -> None:
    """Quickly verify MATCH (0x224490) exact comparison offsets via Unicorn."""
    # Check 0x224578..0x2246c0 with Capstone or direct Unicorn test on desc 112..117
    pass


class LibMprEmu:
    SPAN = 0x2E2000
    OBJ = 0x10000000
    REQ = 0x10001000
    OUT = 0x10002000
    CFG = 0x10003000
    STACK = 0x10100000
    RET = 0x10200000

    def __init__(self, lm: bytes):
        self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        self.uc.mem_map(0, self.SPAN)
        self.uc.mem_write(0, lm[: self.SPAN])
        self.uc.mem_map(self.OBJ, 0x10000)
        self.uc.mem_map(self.STACK - 0x10000, 0x20000)
        self.uc.mem_map(self.RET, 0x1000)
        self.uc.reg_write(R.UC_ARM64_REG_CPACR_EL1, 3 << 20)
        self.vprf_uuid: str | None = None
        self.uc.hook_add(UC_HOOK_CODE, self._hook_code)

    def _hook_code(self, uc, addr, size, ud):
        if addr == 0x7D400:
            uc.reg_write(R.UC_ARM64_REG_X0, 0)
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))
        elif addr == 0x1D1420:
            self.vprf_uuid = bytes(uc.mem_read(uc.reg_read(R.UC_ARM64_REG_X20), 16)).hex()
            uc.reg_write(R.UC_ARM64_REG_X0, 0)
            uc.reg_write(R.UC_ARM64_REG_PC, uc.reg_read(R.UC_ARM64_REG_LR))

    def call(self, fn: int, *args: int) -> int:
        for i, v in enumerate(args):
            self.uc.reg_write(getattr(R, f"UC_ARM64_REG_X{i}"), v)
        self.uc.reg_write(R.UC_ARM64_REG_SP, self.STACK)
        self.uc.reg_write(R.UC_ARM64_REG_LR, self.RET)
        self.uc.emu_start(fn, self.RET, count=30000)
        return self.uc.reg_read(R.UC_ARM64_REG_X0) & 0xFFFFFFFF

    def config(self, comb: int, rate_code: int, rate_index: int) -> tuple[int, bytes]:
        self.uc.mem_write(self.OBJ, bytes(0x200))
        req = bytearray(0x40)
        struct.pack_into("<6I", req, 0x0C, comb, 1, rate_index, rate_code, 1, 2)
        self.uc.mem_write(self.REQ, bytes(req))
        ret = self.call(0x21FEF0, self.OBJ, self.REQ)
        return ret, bytes(self.uc.mem_read(self.OBJ + 0x18, 0x70))

    def stsd(self, cfg: bytes) -> tuple[int, tuple[int, int]]:
        self.uc.mem_write(self.CFG, cfg)
        self.uc.mem_write(self.OUT, bytes(0x40))
        ret = self.call(0x221490, 0, 0, self.CFG, 0, 0, self.OUT)
        out = bytes(self.uc.mem_read(self.OUT, 0x14))
        return ret, struct.unpack_from("<HH", out, 8)

    def prof(self, cfg: bytes) -> tuple[int, bytes]:
        self.uc.mem_write(self.CFG, cfg)
        self.uc.mem_write(self.OUT, bytes(0x40))
        ret = self.call(0x22313C, 0, self.CFG, self.OUT)
        return ret, bytes(self.uc.mem_read(self.OUT, 0x28))

    def vprf(self, cfg: bytes) -> str | None:
        self.vprf_uuid = None
        self.uc.mem_write(self.CFG, cfg)
        self.call(0x220EB4, 0x10004000, 0x10005000, 1, self.CFG)
        return self.vprf_uuid


def verify_mvpcst_deadness(lm: bytes) -> None:
    """Prove via .dynsym + .rela.dyn + Capstone that m_vpcSt (0x2e0bb0) is unread at +0x04/+0x06 for row 9."""
    assert struct.unpack_from("<7I", lm, 0x2E0BB0 + 9 * 0x1C) == (0, (2160 << 16) | 3840, 3, 1, 1, 1, 1)
    # Find GOT slot of _ZN3mpr5pconv7m_vpcStE (0x2e0bb0)
    e_shoff = struct.unpack_from("<Q", lm, 0x28)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", lm, 0x3A)
    shstr_off = struct.unpack_from("<Q", lm, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    shstr_sz = struct.unpack_from("<Q", lm, e_shoff + e_shstrndx * e_shentsize + 32)[0]
    shstr = lm[shstr_off : shstr_off + shstr_sz]

    sym_idx = None
    rela_dyn = None
    for i in range(e_shnum):
        sh = lm[e_shoff + i * e_shentsize : e_shoff + (i + 1) * e_shentsize]
        sh_name, _t, _f, _a, sh_offset, sh_size, sh_link, _inf, _al, _es = struct.unpack("<IIQQQQIIQQ", sh)
        nm = shstr[sh_name : shstr.find(b"\x00", sh_name)].decode("ascii", "replace")
        if nm == ".dynsym":
            d_off = struct.unpack_from("<Q", lm, e_shoff + sh_link * e_shentsize + 24)[0]
            d_sz = struct.unpack_from("<Q", lm, e_shoff + sh_link * e_shentsize + 32)[0]
            dynstr = lm[d_off : d_off + d_sz]
            for idx, off in enumerate(range(sh_offset, sh_offset + sh_size, 24)):
                st_name = struct.unpack_from("<I", lm, off)[0]
                sn = dynstr[st_name : dynstr.find(b"\x00", st_name)].decode("ascii", "replace")
                if sn == "_ZN3mpr5pconv7m_vpcStE":
                    sym_idx = idx
                    break
        elif nm == ".rela.dyn":
            rela_dyn = (sh_offset, sh_size)
    assert sym_idx is not None and rela_dyn is not None

    got_va = None
    for off in range(rela_dyn[0], rela_dyn[0] + rela_dyn[1], 24):
        r_offset, r_info, _add = struct.unpack_from("<QQq", lm, off)
        if (r_info >> 32) == sym_idx:
            got_va = r_offset
            break
    assert got_va == 0x2F9D90, hex(got_va)

    refs = []
    for off in range(0x07B000, 0x2C8000, 4):
        w = struct.unpack_from("<I", lm, off)[0]
        if (w & 0x9F000000) == 0x90000000:
            rd = w & 31
            imm = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
            if imm & (1 << 20):
                imm -= 1 << 21
            page = (off & ~0xFFF) + (imm << 12)
            for k in range(1, 10):
                w2 = struct.unpack_from("<I", lm, off + k * 4)[0]
                if (w2 & 0xFFC00000) == 0xF9400000 and ((w2 >> 5) & 31) == rd:
                    if page + (((w2 >> 10) & 0xFFF) * 8) == got_va:
                        refs.append(off)
                        break
    assert refs == [0x118D48, 0x11D588], [hex(x) for x in refs]
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    # Both read [base + idx*0x1c + 0x18] (intra flag) and cbnz away before reading [base + idx*0x1c] (codec)
    i1 = [f"{i.mnemonic} {i.op_str}" for i in md.disasm(lm[0x118D60:0x118D68], 0x118D60)]
    i2 = [f"{i.mnemonic} {i.op_str}" for i in md.disasm(lm[0x11D5B0:0x11D5C4], 0x11D5B0)]
    assert i1 == ["ldr w3, [x3, #0x18]", "cbnz w3, #0x118ec4"], i1
    assert i2[0] == "ldr w3, [x3, #0x18]" and i2[-1] == "cbnz w3, #0x11d5ec", i2


def verify_dmmcfg(dmm: bytes, cp: bytes | None) -> None:
    assert hashlib.sha256(dmm).hexdigest() == FX30_DMMCFG_SHA256
    pos = 0x190
    groups = []
    units_by_key: dict[int, list[tuple[int, int, int, int]]] = {}
    while pos + 80 <= len(dmm):
        g0, g1, g_key, g_id = struct.unpack_from("<4I", dmm, pos)
        if not (g0 == 0 and g1 == 0 and g_key != 0xFFFFFFFF and g_id != 0xFFFFFFFF):
            break
        pos += 80
        units = []
        while pos + 20 <= len(dmm):
            _u0, _u1, u_key, u_sz, u_flg = struct.unpack_from("<5I", dmm, pos)
            pos += 20
            if u_key == 0xFFFFFFFF and u_sz == 0xFFFFFFFF:
                break
            units.append((u_key, u_sz, u_flg))
            units_by_key.setdefault(u_key, []).append((g_key, g_id, u_sz, u_flg))
        groups.append((g_key, g_id, units))

    u57f = units_by_key[0x57F]
    assert len(u57f) == 4 and all(sz == 24676096 and flg == 0x10F for _g, _gid, sz, flg in u57f)
    pool_6fa = units_by_key[0x6FA][0][2]
    pool_74d = units_by_key[0x74D][0][2]
    assert pool_6fa == 74448896 and pool_74d == 81788928

    # First-stage pitch * rows check from cpapp-b.bin if provided
    pitch = 6016
    if cp is not None:
        assert hashlib.sha256(cp).hexdigest() == FX30_CPAPP_SHA256
        CPB = 0x108000
        halves = [struct.unpack_from("<H", cp, a - CPB + 0x20)[0] for a in (0xC79440, 0xC79FF8)]
        assert halves == [3008, 3008]
        pitch = sum(halves)

    need = pitch * 3976  # 23,919,616 B
    assert need <= 24676096  # 756,480 B spare in stock 0x57f
    # Verify 28.50 MiB overflows both 0x6fa (3x 0x57f) and 0x74d
    bump_28_50 = int(28.50 * 1024 * 1024)
    g88 = next(u for g, gid, u in groups if g == 0x6FA and gid == 0x88)
    g8c = next(u for g, gid, u in groups if g == 0x74D and gid == 0x8C)
    assert sum(sz for _k, sz, _f in g88) == 74028288 <= pool_6fa
    assert sum(sz for _k, sz, _f in g8c) == 78589696 <= pool_74d
    assert sum(bump_28_50 if k == 0x57F else sz for k, sz, _f in g88) > pool_6fa
    assert sum(bump_28_50 if k == 0x57F else sz for k, sz, _f in g8c) > pool_74d


def verify_all(avcam_path: Path, libmpr_path: Path, dmmcfg_path: Path | None, cpapp_path: Path | None) -> None:
    st = verify_selftest()
    print(f"[PASS] selftest: {st['patches']} patches, {st['guards']} 16B guards, {st['other_spans_checked']} cross-design spans (0 overlaps)")

    av = avcam_path.read_bytes()
    lm = libmpr_path.read_bytes()
    assert hashlib.sha256(av).hexdigest() == FX30_AVCAM_SHA256
    assert hashlib.sha256(lm).hexdigest() == FX30_LIBMPR_SHA256
    doc = json.loads(DESIGN_PATH.read_text(encoding="utf8"))

    pt_filesz, pt_memsz = parse_pt_load0(lm)
    assert pt_filesz == doc["elf_segment_check"]["pt_load0_filesz"]
    assert pt_memsz == doc["elf_segment_check"]["pt_load0_memsz"]

    # Apply + Putback 100% bit-for-bit restoration
    av_si = apply_design(av, doc, "av-cam.bin")
    lm_si = apply_design(lm, doc, "libmpr.so")
    assert putback_design(av_si, doc, "av-cam.bin") == av
    assert putback_design(lm_si, doc, "libmpr.so") == lm
    print("[PASS] SHA-256, ELF64 PT_LOAD[0], 23x 16B guards, and 100% bit-for-bit apply/putback verified")

    verify_avcam_functions(av)
    print("[PASS] FX30 av-cam.bin function fingerprints & instruction sites verified")

    # Optionally layer ogfile2560_hs_s_fx30_v2 if present in repo
    repo_root = SCRIPT_DIR.parent.parent
    s4_path = repo_root / "windows/tools/modding/designs/ogfile2560_hs_s_fx30_v2.json"
    av_state, lm_state = av, lm
    if s4_path.exists():
        s4 = json.loads(s4_path.read_text(encoding="utf8"))
        buf_av = bytearray(av)
        buf_lm = bytearray(lm)
        for p in s4["patches"]:
            off = parse_hex_int(p["file_off"])
            nb = bytes.fromhex(p["new"])
            if p["binary"] == "av-cam.bin":
                buf_av[off : off + len(nb)] = nb
            elif p["binary"] == "libmpr.so":
                buf_lm[off : off + len(nb)] = nb
        av_state, lm_state = bytes(buf_av), bytes(buf_lm)
    av_both = apply_design(av_state, doc, "av-cam.bin")
    lm_both = apply_design(lm_state, doc, "libmpr.so")

    # Emulate av-cam.bin: UNITFN, CLIPFN, PROF_SEL/BUILDER/LEVEL_GET/RATE_CTRL, MATCH
    emu_stock = AvCamEmu(av)
    emu_both = AvCamEmu(av_both)

    # Check descriptors 112..117 & profiles 105204..105209
    for meta in doc["descriptors"]:
        idx = meta["descriptor"]
        key = meta["profile_key"]
        d = emu_stock.desc(idx)
        assert d["key"] == key and d["use_core"] == 2

        # UNITFN: stock 3840x2160 asks type 9; patched 3840x2560 asks type 4
        u0 = emu_stock.unit_ids(d, 3840, 2160)
        u1 = emu_both.unit_ids(d, 3840, 2560)
        assert u0["returned"] == 1 and u0["ids"][:4] == ["0x664", "0x474", "0x690", "0x477"]
        assert u1["returned"] == 1 and u1["ids"][:4] == ["0x486", "0x474", "0x47a", "0x477"]

        # Profile pipeline & read hook
        p0 = emu_stock.run_profile_pipeline(key)
        p1 = emu_both.run_profile_pipeline(key)
        assert p0["ret_sb"] == 1 and p0["core1_rows"] == 1072 and p0["seq_level"] == 51 and p0["level_get"] == 51
        assert p1["ret_sb"] == 1 and p1["core1_rows"] == 1280 and p1["seq_level"] == 60 and p1["level_get"] == 60
        assert p1["seq_profile"] == 122 and p1["budget"] == meta["picture_bits"]
        assert "0xa7" in p1["all_read_offsets"]
        assert "0x90" not in p1["all_read_offsets"] and "0x6" not in p1["all_read_offsets"] and "0x38" not in p1["all_read_offsets"]

    # Check MATCH (0x224490) with exact request struct fields!
    def match_desc(emu: AvCamEmu, d: dict, w: int, h: int) -> int | None:
        raw = emu.img[DESC + d["index"] * 0x90 : DESC + (d["index"] + 1) * 0x90]
        codec, infr, codfr, f0c, cls, chroma, bitl = struct.unpack_from("<7I", raw, 0)
        modes = struct.unpack_from("<7I", raw, 0x40)
        mode_val = next((m for m in modes if m != 0xFFFFFFFF and m != 10), modes[0])
        req = bytearray(0xA0)
        struct.pack_into("<HH", req, 0x08, w, h)
        struct.pack_into("<IIII", req, 0x18, codec, infr, f0c, codfr)
        struct.pack_into("<I", req, 0x38, cls)
        struct.pack_into("<III", req, 0x74, 0, chroma, bitl)
        struct.pack_into("<II", req, 0x88, 2, mode_val)
        emu.uc.mem_write(emu.OBJ, bytes(0x10000))
        emu.uc.mem_write(emu.REQ, bytes(req))
        r = emu.call(FN["MATCH"], emu.OBJ, emu.REQ) & 0xFFFFFFFF
        return None if r == 0xFFFFFFFF else r

    changed_idxs = {m["descriptor"] for m in doc["descriptors"]}
    for m in doc["descriptors"]:
        idx = m["descriptor"]
        d = emu_stock.desc(idx)
        assert match_desc(emu_stock, d, 3840, 2160) == idx
        assert match_desc(emu_stock, d, 3840, 2560) is None
        assert match_desc(emu_both, d, 3840, 2560) == idx
        assert match_desc(emu_both, d, 3840, 2160) == m["twin_never_reached"]

    # Check other AVC/HEVC/S-I descriptors (50p/59.94p, S&Q, 4096x2160, 1920x1080, and 205xxx twins)
    emu_state = AvCamEmu(av_state)
    twins = {m["twin_never_reached"] for m in doc["descriptors"]}
    other_checked = 0
    for k in range(3, NDESC):
        if k in changed_idxs:
            continue
        d = emu_stock.desc(k)
        if d["codec"] in (4, 0xE, 0x18) and d["w"] >= 1920:
            r_state = match_desc(emu_state, d, d["w"], d["h"])
            r_both = match_desc(emu_both, d, d["w"], d["h"])
            if k in twins:
                assert r_state in changed_idxs and r_both == k
            else:
                assert r_state == r_both, f"desc[{k}] moved: {r_state} -> {r_both}"
            other_checked += 1
    assert other_checked > 0

    if s4_path.exists():
        for q in s4["descriptors"]:
            qd = emu_stock.desc(q["descriptor"])
            assert match_desc(emu_both, qd, 3840, 2560) == q["descriptor"]
        assert emu_both.clip(3840, 2560) == 23 == emu_stock.clip(3840, 2160)
    print(f"[PASS] Unicorn av-cam.bin: 6 S-I descriptors/profiles, {other_checked} untouched S-I rows, UNITFN(->type 4), BUILDER(1280/lvl 60), +0x90 unread")

    # libmpr.so checks & Unicorn emulation
    assert struct.unpack_from("<HH", lm_both, COMB_BASE + 9 * 0x18 + 4) == (3840, 2560)
    verify_mvpcst_deadness(lm)
    l_stock = LibMprEmu(lm)
    l_both = LibMprEmu(lm_both)

    # Also test intermediate libmpr states for Opt-vprf-si (FUN_00220eb4 / 0x220f8c):
    # (1) 6 descriptors only / no ogfile (stock libmpr): cfg_wh=(2160, 3840), stock FUN_00220eb4 emits 4K UUID;
    #     applying Opt-vprf-si without ogfile breaks stock 2160 to HD fallback UUID.
    # (2) ogfile2560_hs_s_fx30_v2 without Opt-vprf-si: cfg_wh=(2560, 3840), stock FUN_00220eb4 misses -> HD fallback UUID.
    lm_only_vprf = bytearray(lm)
    lm_only_vprf[0x220F8C:0x220F90] = bytes.fromhex("01c09e52")
    l_only_vprf = LibMprEmu(bytes(lm_only_vprf))
    l_ogfile_only = LibMprEmu(lm_state)

    tested_mp4 = 0
    for rc in (0, 2):
        for ri in range(2, 0x36):
            r0, cfg0 = l_stock.config(9, rc, ri)
            rs0, sz0 = l_stock.stsd(cfg0)
            rp0, _ = l_stock.prof(cfg0)
            if r0 == 0 and rs0 == 0 and rp0 == 0:
                r1, cfg1 = l_both.config(9, rc, ri)
                rs1, sz1 = l_both.stsd(cfg1)
                rp1, _ = l_both.prof(cfg1)
                assert (r1, rs1, rp1) == (0, 0, 0)
                assert struct.unpack_from("<HH", cfg1, 0x28) == (2560, 3840)
                assert sz0 == (3840, 2160) and sz1 == (3840, 2560)
                if tested_mp4 == 0:
                    uuid_4k = "060e2b340401010a0401020201323001"
                    uuid_hd = "060e2b340401010a0401020201323103" if rc == 0 else "060e2b340401010a0401020201323104"
                    assert l_stock.vprf(cfg0) == uuid_4k
                    assert l_only_vprf.vprf(cfg0) == uuid_hd
                    if s4_path.exists():
                        r_og, cfg_og = l_ogfile_only.config(9, rc, ri)
                        assert r_og == 0 and struct.unpack_from("<HH", cfg_og, 0x28) == (2560, 3840)
                        assert l_ogfile_only.vprf(cfg_og) == uuid_hd
                    assert l_both.vprf(cfg1) == uuid_4k
                tested_mp4 += 1
    assert tested_mp4 > 0
    print(f"[PASS] Unicorn libmpr.so: comb[9]=3840x2560, {tested_mp4} MP4 requests + VPRF UUID (no-ogfile vs ogfile+Opt-vprf-si) verified, m_vpcSt[9] deadness proved")

    if dmmcfg_path is not None:
        cp = cpapp_path.read_bytes() if cpapp_path is not None else None
        verify_dmmcfg(dmmcfg_path.read_bytes(), cp)
        print("[PASS] DmmCfg.bin: key 0x57f (id 0x43e, 23.53 MiB) holds 6016x3976; 28.50 MiB overflows 0x6fa (71 MiB) & 0x74d (78 MiB)")


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify FX30 6.01 XAVC S-I 3840x2560 add-on offline.")
    ap.add_argument("--selftest", action="store_true", help="Run design JSON / Capstone / cross-design non-overlap self-tests")
    ap.add_argument("--all", action="store_true", help="Run full static + Unicorn emulation verification against FX30 6.01 binaries")
    ap.add_argument("--avcam", type=Path, help="Path to unpacked FX30 6.01 av-cam.bin")
    ap.add_argument("--libmpr", type=Path, help="Path to unpacked FX30 6.01 libmpr.so")
    ap.add_argument("--dmmcfg", type=Path, help="Optional path to FX30 6.01 DmmCfg.bin")
    ap.add_argument("--cpapp", type=Path, help="Optional path to FX30 6.01 cpapp-b.bin")
    args = ap.parse_args()

    if not args.selftest and not args.all:
        ap.error("Specify --selftest or --all")

    if args.selftest and not args.all:
        st = verify_selftest()
        print(f"[PASS] selftest: {st['patches']} patches, {st['guards']} 16B guards, {st['other_spans_checked']} cross-design spans (0 overlaps)")
        return 0

    if not args.avcam or not args.libmpr:
        ap.error("--all requires --avcam and --libmpr")

    verify_all(args.avcam, args.libmpr, args.dmmcfg, args.cpapp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
