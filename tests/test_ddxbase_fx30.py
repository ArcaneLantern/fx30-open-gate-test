# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Maximapple (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the author above, Arcane Lantern, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
"""Offline tests and Unicorn emulation for ddxbase_fx30_v1 (FX30 6.01 open-gate dead/hot-pixel fix).

Always runs (no firmware files required):
  - Design JSONs, disjointness from all existing FX30 cpapp-b.bin designs, generated C headers,
    SHA-256 library pins, ELF DT_NEEDED checks
  - fx30_run / fx30_apply / desktop/kit_options.json / launcher wiring and one-session dry-run/selftest
  - Full AArch64 Unicorn emulation of all 5 compiled .so binaries (E15, D16, E16, E17, D17):
    read-only check, apply, idempotency, putback, guard/site refusals, and readback-failure rollbacks

Runs additionally when FX30 6.01 cpapp-b.bin is provided via FX30_CPAPP_B (or windows/work/extracted/...):
  - Full ARM32 Thumb-2 Unicorn end-to-end execution on real cpapp-b.bin (stock pass-through across all 5
    drive modes, bug repro showing Left shift + Right 100% dropout, cave-only unreachable, patched open-gate
    3976 rows at y=94 & y=96 across all 5 modes L+R exact BASE redirect, flips, factory-only BASE,
    Active/crop/still pass-through, missing-BASE fallback, DDX disabled, and direct execution on the exact
    RAM patched by D16+E16 ELFs followed by E17+D17 bit-exact restore).
"""
import hashlib
import json
import os
import struct
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CT6 = ROOT / "windows/tools/camera_tests/CT6_memory_read_check"
DES = ROOT / "windows/tools/modding/designs"
HLP = CT6 / "helper"
HFX = CT6 / "helper_fx30"
BASE = 0x108000

sys.path.insert(0, str(CT6))
sys.path.insert(0, str(CT6.parent / "CT1_usb_first_contact"))
import ct1_common as c  # noqa: E402
import fx30_apply  # noqa: E402
import fx30_run  # noqa: E402

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_ARCH_ARM64, UC_MODE_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_INTR
    from unicorn import arm_const as R32
    from unicorn import arm64_const as A64
    HAS_UNICORN = True
except ImportError:
    HAS_UNICORN = False

try:
    import Cryptodome  # noqa: F401
    HAS_CRYPTO = True
except ImportError:
    try:
        import Crypto  # noqa: F401
        HAS_CRYPTO = True
    except ImportError:
        HAS_CRYPTO = False

FX30_OG_MODES = (0x0820, 0x0880, 0x0890, 0x08C0, 0x08D0)
FX30_STOCK_H = 3356
FX30_OG_H = 3976
FX30_STOCK_Y = 406
FX30_OG_Y = 94
FX30_SLICES = {1: (134, 3304), 2: (2782, 3328)}

FX30_THUMB_STUBS = {
    0x58C9A8: "twai_flg",
    0x58BCB0: "set_flg",
    0x58C140: "clr_flg",
    0x5220CC: "tail_set_flg",
    0x723B2C: "dma_stop",
    0x320010: "log_start",
    0x723D86: "set_hw_origin",
    0x8246AC: "log_fast",
    0x254740: "fast_dma330",
    0x82478E: "log_mismatch",
    0x723D3E: "commit_sram",
    0x8247B6: "log_done",
    0x723D6C: "hw_enable",
    0xA91E6C: "printf",
}
FX30_FACTORY_PIXELS = [
    (600, 140),     # top open-gate band, Left (x % 4 == 0)
    (601, 142),     # Left (x % 4 == 1)
    (602, 144),     # Left (x % 4 == 2)
    (603, 146),     # Left (x % 4 == 3)
    (4801, 180),    # top open-gate band, Right
    (1202, 2000),   # center, Left
    (3123, 2000),   # center, L/R overlap
    (4600, 2000),   # center, Right
    (803, 3920),    # bottom open-gate band, Left
    (5402, 3960),   # bottom open-gate band, Right
]
FX30_USER_PIXELS = [
    (901, 240),     # top open-gate band, Left (user Pixel Mapping)
    (1602, 2400),   # center, Left (user)
    (4403, 2400),   # center, Right (user)
    (5200, 4000),   # bottom open-gate band, Right (user)
]


def _find_cpapp():
    candidates = []
    if os.environ.get("FX30_CPAPP_B"):
        candidates.append(Path(os.environ["FX30_CPAPP_B"]))
    candidates.append(ROOT / "windows/work/extracted/fx30_601/0700_part_image/dev/nflasha8/cpapp-b.bin")
    candidates.append(ROOT / "windows/work/extracted/fx30_601/0700_part_image/dev/nflasha8_unpacked/cpapp-b.bin")
    for p in candidates:
        if p.is_file():
            return p
    return None


def _elf_needed(so_path):
    elf = so_path.read_bytes()
    off, es, num = struct.unpack_from("<Q", elf, 0x20)[0], *struct.unpack_from("<HH", elf, 0x36)
    ph = [struct.unpack_from("<IIQQQQQQ", elf, off + k * es) for k in range(num)]
    va2off = lambda va: next(p[2] + va - p[3] for p in ph if p[0] == 1 and p[3] <= va < p[3] + p[5])
    dyn = next(p for p in ph if p[0] == 2)
    tags, needed = {}, []
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        needed.append(v) if t == 1 else tags.__setitem__(t, v)
    cstr = lambda o: elf[o:elf.index(b"\0", o)].decode()
    return [cstr(va2off(tags[5]) + n) for n in needed]


def _load_elf_arm64(so_path):
    elf = so_path.read_bytes()
    off, es, num = struct.unpack_from("<Q", elf, 0x20)[0], *struct.unpack_from("<HH", elf, 0x36)
    ph = [struct.unpack_from("<IIQQQQQQ", elf, off + k * es) for k in range(num)]
    SOB, STUB, BUF, PHYS, STACK, STOP = 0x10000000, 0x20000000, 0x30000000, 0x410000000, 0x40000000, 0x50000000
    mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    mu.reg_write(A64.UC_ARM64_REG_CPACR_EL1, mu.reg_read(A64.UC_ARM64_REG_CPACR_EL1) | (3 << 20))
    for base, size in ((SOB, 0x100000), (STUB, 0x1000), (BUF, 0x2000), (STACK, 0x100000), (STOP, 0x1000)):
        mu.mem_map(base, size)
    for p in ph:
        if p[0] == 1:
            mu.mem_write(SOB + p[3], elf[p[2]:p[2] + p[5]])
    va2off = lambda va: next(p[2] + va - p[3] for p in ph if p[0] == 1 and p[3] <= va < p[3] + p[5])
    dyn = next(p for p in ph if p[0] == 2)
    tags, needed = {}, []
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        needed.append(v) if t == 1 else tags.__setitem__(t, v)
    cstr = lambda o: elf[o:elf.index(b"\0", o)].decode()
    assert [cstr(va2off(tags[5]) + n) for n in needed] == ["libsencore.so"]
    name = lambda i: cstr(va2off(tags[5]) + struct.unpack_from("<I", elf, va2off(tags[6]) + 24 * i)[0])
    stubs = {"_Z9dmm_allocjPj": STUB, "_Z8dmm_freej": STUB + 16, "sen_dma_transfer": STUB + 32}
    for a in stubs.values():
        mu.mem_write(a, struct.pack("<I", 0xD65F03C0))
    for t, s in ((7, 8), (23, 2)):
        for o in range(va2off(tags[t]), va2off(tags[t]) + tags[s], 24) if t in tags else ():
            where, info, add = struct.unpack_from("<QQq", elf, o)
            val = SOB + add if info & 0xFFFFFFFF == 1027 else stubs[name(info >> 32)]
            mu.mem_write(SOB + where, struct.pack("<Q", val))
    init = [struct.unpack("<Q", mu.mem_read(SOB + tags[25] + o, 8))[0] for o in range(0, tags[27], 8)]
    return mu, SOB, STUB, BUF, PHYS, STACK, STOP, init


def _run_check_elf(so_path, ram):
    mu, _SOB, STUB, BUF, PHYS, STACK, STOP, init = _load_elf_arm64(so_path)
    st = {"out": bytearray(), "dma_reads": [], "opens": [], "alloc": 0}
    X = lambda n: getattr(A64, "UC_ARM64_REG_X%d" % n)

    def hook_code(uc, addr, _sz, _):
        if addr == STUB:
            uc.mem_write(uc.reg_read(X(1)), struct.pack("<I", 0x42))
            uc.reg_write(X(0), PHYS)
            st["alloc"] += 1
        elif addr == STUB + 16:
            assert uc.reg_read(X(0)) == 0x42
            uc.reg_write(X(0), 0)
            st["alloc"] -= 1
        elif addr == STUB + 32:
            d, src, dst, n = (uc.reg_read(X(i)) for i in range(4))
            assert d == 0, "READ-ONLY checker attempted DMA write!"
            assert dst == PHYS and n == 4096 and src % 4096 == 0 and src >= 0xC0000
            chunk = bytearray(n)
            lo = max(src, BASE)
            hi = min(src + n, BASE + len(ram))
            if hi > lo:
                chunk[lo - src:hi - src] = ram[lo - BASE:hi - BASE]
            uc.mem_write(BUF, bytes(chunk))
            st["dma_reads"].append((src, n))
            uc.reg_write(X(0), 0)

    def hook_svc(uc, _i, _):
        nr, a0, a1, a2, a3, a4, a5 = (uc.reg_read(X(i)) for i in (8, 0, 1, 2, 3, 4, 5))
        if nr == 56:
            raw = uc.mem_read(a1, 128)
            path = raw[:raw.index(0)].decode()
            st["opens"].append((path, a2))
            if path == "/dev/mem":
                assert (a2 & 3) == 0, "checker must open /dev/mem O_RDONLY!"
                r = 4
            else:
                r = 3
        elif nr == 64:
            st["out"].extend(uc.mem_read(a1, a2))
            r = a2
        elif nr == 57:
            r = 0
        elif nr == 222:
            assert a2 == 1 and a4 == 4 and a5 == PHYS
            r = BUF
        elif nr == 215:
            r = 0
        else:
            raise AssertionError("unexpected syscall %d" % nr)
        uc.reg_write(X(0), r & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(UC_HOOK_INTR, hook_svc)
    for fn in init:
        mu.reg_write(A64.UC_ARM64_REG_SP, STACK + 0xF0000)
        mu.reg_write(A64.UC_ARM64_REG_X30, STOP)
        mu.emu_start(fn, STOP)
    assert st["alloc"] == 0
    return st["out"].decode(), st


def _run_write_elf(so_path, ram, fail_readback_after=None):
    mu, _SOB, STUB, BUF, PHYS, STACK, STOP, init = _load_elf_arm64(so_path)
    st = {"out": bytearray(), "writes": [], "alloc": 0, "n_writes": 0, "corrupt_next_read": False, "fds": {}}
    X = lambda n: getattr(A64, "UC_ARM64_REG_X%d" % n)

    def hook_code(uc, addr, _sz, _):
        if addr == STUB:
            uc.mem_write(uc.reg_read(X(1)), struct.pack("<I", 0x42))
            uc.reg_write(X(0), PHYS)
            st["alloc"] += 1
        elif addr == STUB + 16:
            assert uc.reg_read(X(0)) == 0x42
            uc.reg_write(X(0), 0)
            st["alloc"] -= 1
        elif addr == STUB + 32:
            d, src, dst, n = (uc.reg_read(X(i)) for i in range(4))
            if d == 0:
                assert dst == PHYS and src >= BASE and src + n <= BASE + len(ram)
                data = bytearray(ram[src - BASE:src - BASE + n])
                if st["corrupt_next_read"]:
                    for i in range(len(data)):
                        data[i] ^= 0x55
                    st["corrupt_next_read"] = False
                uc.mem_write(BUF, bytes(data))
            elif d == 1:
                assert src == PHYS and n == 64 and (dst & 63) == 0
                old_line = bytes(ram[dst - BASE:dst - BASE + 64])
                new_line = bytes(uc.mem_read(BUF, 64))
                diffs = [i for i in range(64) if old_line[i] != new_line[i]]
                ram[dst - BASE:dst - BASE + 64] = new_line
                st["writes"].append((dst, diffs))
                st["n_writes"] += 1
                if fail_readback_after is not None and st["n_writes"] == fail_readback_after:
                    st["corrupt_next_read"] = True
            else:
                raise AssertionError("bad DMA dir %d" % d)
            uc.reg_write(X(0), 0)

    def hook_svc(uc, _i, _):
        nr, a0, a1, a2, a3, a4, a5 = (uc.reg_read(X(i)) for i in (8, 0, 1, 2, 3, 4, 5))
        if nr == 56:
            raw = uc.mem_read(a1, 128)
            path = raw[:raw.index(0)].decode()
            if path == "/dev/mem":
                r = 4
            elif path.endswith("readcheck_result.txt"):
                r = 3
            elif path.startswith("/proc/"):
                r = 5
                st["fds"][5] = [b"im.elf\x00", 0]
            else:
                r = -2
        elif nr == 63:
            if a0 in st["fds"]:
                buf, pos = st["fds"][a0]
                chunk = buf[pos:pos + a2]
                if chunk:
                    uc.mem_write(a1, chunk)
                st["fds"][a0][1] = pos + len(chunk)
                r = len(chunk)
            else:
                r = 0
        elif nr == 64:
            if a0 == 3:
                st["out"].extend(uc.mem_read(a1, a2))
            r = a2
        elif nr == 57:
            st["fds"].pop(a0, None)
            r = 0
        elif nr == 222:
            assert a4 == 4 and a5 == PHYS
            r = BUF
        elif nr in (61, 78, 160, 215, 172, 173, 174, 175, 176, 177):
            r = 0 if nr != 172 else 100
        else:
            raise AssertionError("unexpected syscall %d" % nr)
        uc.reg_write(X(0), r & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(UC_HOOK_INTR, hook_svc)
    for fn in init:
        mu.reg_write(A64.UC_ARM64_REG_SP, STACK + 0xF0000)
        mu.reg_write(A64.UC_ARM64_REG_X30, STOP)
        mu.emu_start(fn, STOP)
    assert st["alloc"] == 0
    return st["out"].decode(), st


def _pack_ddx_list(pixels):
    grouped = {}
    for x, y in pixels:
        key = (y, x >> 2)
        grouped[key] = grouped.get(key, 0) | (1 << (x & 3))
    words = [((y & 0x3FFF) << 16) | ((x4 & 0xFFF) << 4) | (mask & 0xF) for (y, x4), mask in sorted(grouped.items())]
    words.append(0x3FFEFFE0)
    return struct.pack("<%dI" % len(words), *words)


def _unpack_ddx_sram(raw, x_off=0, y_off=0, check_order=False):
    pts = []
    prev_key = None
    seen_pad = False
    for i in range(0, len(raw), 4):
        w = struct.unpack_from("<I", raw, i)[0]
        if w == 0 or w == 0x3FFEFFE0:
            break
        if w == 0xFFFFFFFF:
            seen_pad = True
            continue
        assert not seen_pad, f"data word after 0xffffffff pad: {w:#x}"
        y = (w >> 16) & 0x3FFF
        x4 = (w >> 4) & 0xFFF
        if check_order:
            key = (y, x4)
            assert prev_key is None or key > prev_key, f"non-monotonic SRAM key {key} after {prev_key}"
            prev_key = key
        for b in range(4):
            if w & (1 << b):
                pts.append(((x4 << 2) + b + x_off, y + y_off))
    return pts


def _build_backup_table(mu, tbl_va, pool_va, entries):
    mu.mem_write(tbl_va, b"\x00" * 0x20F0)
    mu.mem_write(tbl_va + 0x08, struct.pack("<I", pool_va))
    mu.mem_write(tbl_va + 0x10, struct.pack("<I", len(entries)))
    mu.mem_write(tbl_va + 0x14, struct.pack("<I", len(entries)))
    mu.mem_write(tbl_va + 0x20E8, struct.pack("<I", 0))
    cur_off = 0
    for idx, (img5, attr12, ddx) in enumerate(entries):
        mu.mem_write(tbl_va + 0x18 + idx * 8, img5 + b"\x00" + struct.pack("<H", idx))
        mu.mem_write(tbl_va + 0x978 + idx * 8, struct.pack("<II", cur_off, len(ddx)))
        mu.mem_write(tbl_va + 0x12D8 + idx * 12, attr12)
        mu.mem_write(pool_va + cur_off, ddx)
        cur_off += len(ddx)


def _run_thumb_ddx(fw_bytes, mode, rect_h, split_ch, rect_y_override=None,
                   rect_x_override=None, factory_pixels=None, user_pixels=None,
                   include_base_factory=True, include_base_user=True,
                   flip_h=0, flip_v=0, ddx_disabled=False):
    if factory_pixels is None:
        factory_pixels = FX30_FACTORY_PIXELS
    if user_pixels is None:
        user_pixels = FX30_USER_PIXELS
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    fw_start = BASE & ~0xFFF
    fw_size = ((BASE - fw_start + len(fw_bytes) + 0xFFF) & ~0xFFF)
    mu.mem_map(fw_start, fw_size)
    mu.mem_write(BASE, fw_bytes)

    fw_end = fw_start + fw_size
    mapped = set()
    for a in (0x137850C, 0x137A5FC, 0x13781EC, 0x1605F8A, 0x15B13A0, 0x1AC5E30):
        pg = a & ~0xFFFF
        if pg >= fw_end and pg not in mapped:
            mu.mem_map(pg, 0x10000)
            mapped.add(pg)
    for base_m, sz in ((0x20000000, 0x80000), (0xF3500000, 0x800000), (0xFF000000, 0x100000)):
        mu.mem_map(base_m, sz)

    mu.mem_write(0x13781EC, struct.pack("<I", 0 if ddx_disabled else 1))
    mu.mem_write(0x1605F8A, b"\x00")
    mu.mem_write(0x15B13A0, b"\x07")
    mu.mem_write(0x1AC5E30, b"\x01\x02")

    def crop_slice(pxs, x0, y0, w, h):
        return [(x - x0, y - y0) for (x, y) in pxs if x0 <= x < x0 + w and y0 <= y < y0 + h]

    flip_bits = ((flip_v & 1) << 5) | ((flip_h & 1) << 6)
    attr_flip = ((flip_v & 1) << 2) | ((flip_h & 1) << 3)
    lx, lw = FX30_SLICES[1]
    rx, rw = FX30_SLICES[2]

    def make_entries(pxs, include_base):
        ents = []
        for dm in FX30_OG_MODES:
            ents.append((
                struct.pack("<IB", dm, 1 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip, 0, lx, FX30_STOCK_Y, lw, FX30_STOCK_H, 1, 0),
                _pack_ddx_list(crop_slice(pxs, lx, FX30_STOCK_Y, lw, FX30_STOCK_H)),
            ))
            ents.append((
                struct.pack("<IB", dm, 2 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip, 0, rx, FX30_STOCK_Y, rw, FX30_STOCK_H, 1, 0),
                _pack_ddx_list(crop_slice(pxs, rx, FX30_STOCK_Y, rw, FX30_STOCK_H)),
            ))
        for dm in (0x2820, 0x28C0, 0x28D0):
            ents.append((
                struct.pack("<IB", dm, 1 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip, 0, 784, 770, 2360, 2624, 1, 0),
                _pack_ddx_list(crop_slice(pxs, 784, 770, 2360, 2624)),
            ))
        ents.append((
            struct.pack("<IB", 0x0830, 1 | flip_bits),
            struct.pack("<BBHHHHBB", attr_flip, 0, 304, 502, 2840, 3164, 1, 0),
            _pack_ddx_list(crop_slice(pxs, 304, 502, 2840, 3164)),
        ))
        ents.append((
            struct.pack("<IB", 0xA000, 1 | flip_bits),
            struct.pack("<BBHHHHBB", attr_flip, 0, 0, 0, 3118, 4128, 1, 0),
            _pack_ddx_list(crop_slice(pxs, 0, 0, 3118, 4128)),
        ))
        if include_base:
            ents.append((
                struct.pack("<IB", 0x8000, 0x10 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip | 0x02, 0, 0, 0, 0, 0, 1, 0),
                _pack_ddx_list(pxs),
            ))
        return ents

    _build_backup_table(mu, 0x137850C, 0x20040000, make_entries(factory_pixels, include_base_factory))
    _build_backup_table(mu, 0x137A5FC, 0x20050000, make_entries(user_pixels, include_base_user))

    CTX, HW, SB = 0x20020000, 0x20020100, 0x20020200
    mu.mem_write(CTX, struct.pack("<I", 0xFFFF) + b"\x00" * 0x3C)
    mu.mem_write(HW + 4, struct.pack("<I", 0xF3500000 if split_ch == 1 else 0xF3510000))
    mu.mem_write(SB, struct.pack("<IIII", 1, 0, 1, 0))

    RET_SENTINEL = 0x2001FFF0
    SP = 0x2001FE00
    DESC, RECT, IMG5 = SP + 0x18, SP + 0x0C, 0x20020300
    mu.mem_write(SP, b"\x00" * 0x80)
    saved = [0x11111111, 0x22222222, 0x33333333, 0x44444444,
             0x55555555, 0x66666666, 0x77777777, 0x88888888, RET_SENTINEL | 1]
    mu.mem_write(SP + 0x3C, struct.pack("<9I", *saved))

    if mode == 0xA000:
        rect_x, rect_y, rect_w = 0, 0, 3118
    elif mode == 0x0830:
        rect_x, rect_y, rect_w = 304, 502, 2840
    elif mode in (0x2820, 0x28C0, 0x28D0) and rect_h == 2624:
        rect_x, rect_y, rect_w = 784, 770, 2360
    else:
        rect_x, rect_w = FX30_SLICES[split_ch]
        if rect_x_override is not None:
            rect_x = rect_x_override
        rect_y = rect_y_override if rect_y_override is not None else (FX30_STOCK_Y if rect_h == FX30_STOCK_H else FX30_OG_Y)
    mu.mem_write(RECT, struct.pack("<HHii", rect_h, rect_w, rect_y, rect_x))
    mu.mem_write(IMG5, struct.pack("<IB", mode, split_ch | flip_bits))

    trace = {
        "fast_dma_called": False,
        "mismatch_called": False,
        "hw_origin": None,
        "dma_lists": [],
        "sram_lens": [],
        "sram_offs": [],
        "cave_entered": False,
        "lookup_calls": 0,
    }

    def hook_code(uc, addr, _sz, _):
        if addr == 0xB79DC0:
            trace["cave_entered"] = True
        if addr == 0x825CEA:
            trace["lookup_calls"] += 1
        if addr == 0x825BA2:
            uc.reg_write(R32.UC_ARM_REG_PC, (0x825BA2 + 4) | 1)
            return
        if addr == 0x824E46:
            uc.reg_write(R32.UC_ARM_REG_R0, CTX)
            uc.reg_write(R32.UC_ARM_REG_PC, uc.reg_read(R32.UC_ARM_REG_LR))
            return
        if addr in FX30_THUMB_STUBS:
            name = FX30_THUMB_STUBS[addr]
            if name == "twai_flg":
                uc.reg_write(R32.UC_ARM_REG_R0, 0)
            elif name == "set_hw_origin":
                trace["hw_origin"] = (uc.reg_read(R32.UC_ARM_REG_R2) << 2, uc.reg_read(R32.UC_ARM_REG_R1))
            elif name == "fast_dma330":
                trace["fast_dma_called"] = True
                p_arr, l_arr = uc.reg_read(R32.UC_ARM_REG_R1), uc.reg_read(R32.UC_ARM_REG_R2)
                for k in range(2):
                    ptr = struct.unpack("<I", uc.mem_read(p_arr + k * 4, 4))[0]
                    ln = struct.unpack("<I", uc.mem_read(l_arr + k * 4, 4))[0]
                    if ln > 0:
                        trace["dma_lists"].append(bytes(uc.mem_read(ptr, ln)))
            elif name == "commit_sram":
                trace["mismatch_called"] = True
                trace["sram_lens"] = list(struct.unpack("<II", uc.mem_read(uc.reg_read(R32.UC_ARM_REG_R2), 8)))
                trace["sram_offs"] = list(struct.unpack("<II", uc.mem_read(uc.reg_read(R32.UC_ARM_REG_R1), 8)))
            uc.reg_write(R32.UC_ARM_REG_PC, uc.reg_read(R32.UC_ARM_REG_LR))

    mu.hook_add(UC_HOOK_CODE, hook_code)
    mu.reg_write(R32.UC_ARM_REG_SP, SP)
    mu.reg_write(R32.UC_ARM_REG_R0, DESC)
    mu.reg_write(R32.UC_ARM_REG_R1, IMG5)
    mu.reg_write(R32.UC_ARM_REG_R2, SB)
    mu.reg_write(R32.UC_ARM_REG_R5, RECT)
    mu.reg_write(R32.UC_ARM_REG_R6, IMG5)
    mu.reg_write(R32.UC_ARM_REG_R7, SP + 0x58)
    mu.reg_write(R32.UC_ARM_REG_R8, HW)
    mu.reg_write(R32.UC_ARM_REG_R9, SB)
    mu.reg_write(R32.UC_ARM_REG_R11, DESC)
    mu.emu_start(0x825B88 | 1, RET_SENTINEL, count=500000)

    assert mu.reg_read(R32.UC_ARM_REG_SP) == SP + 0x60
    for reg, val in (
        (R32.UC_ARM_REG_R4, 0x55555555), (R32.UC_ARM_REG_R5, 0x66666666),
        (R32.UC_ARM_REG_R6, 0x77777777), (R32.UC_ARM_REG_R7, 0x88888888),
        (R32.UC_ARM_REG_R8, 0x11111111), (R32.UC_ARM_REG_R9, 0x22222222),
        (R32.UC_ARM_REG_R10, 0x33333333), (R32.UC_ARM_REG_R11, 0x44444444),
    ):
        assert mu.reg_read(reg) == val

    corrected = []
    if trace["fast_dma_called"]:
        assert trace["hw_origin"] == (0, 0)
        for buf in trace["dma_lists"]:
            corrected.extend(_unpack_ddx_sram(buf, rect_x, rect_y))
    elif trace["mismatch_called"]:
        assert trace["hw_origin"] == ((rect_x >> 2) << 2, rect_y)
        sram_base = 0xFF080000 if split_ch == 1 else 0xFF0B0000
        hw_base_off = 0 if split_ch == 1 else 0x30000
        # Real HW compares col + hw_origin_x == sram_x, where col = x - rect_x, so corrected sensor x = sram_x + (rect_x & 3).
        for off, ln in zip(trace["sram_offs"], trace["sram_lens"]):
            if ln > 0:
                assert ln % 8 == 0, f"unaligned SRAM write length {ln}"
                raw = bytes(mu.mem_read(sram_base + (off - hw_base_off), ln))
                corrected.extend(_unpack_ddx_sram(raw, rect_x & 3, 0, check_order=True))

    expected_all = [
        (x, y) for (x, y) in (factory_pixels + user_pixels)
        if rect_x <= x < rect_x + rect_w and rect_y <= y < rect_y + rect_h
    ]
    return trace, sorted(set(corrected)), sorted(set(expected_all))


class TestDdxbaseFx30(unittest.TestCase):
    def test_designs_headers_disjointness_and_pins(self):
        full = json.loads((DES / "ddxbase_fx30_v1.json").read_text(encoding="utf-8"))
        cave = json.loads((DES / "ddxbase_fx30_cave_v1.json").read_text(encoding="utf-8"))
        commit = json.loads((DES / "ddxbase_fx30_commit_v1.json").read_text(encoding="utf-8"))
        self.assertEqual(full["design"], "ddxbase_fx30_v1")
        self.assertEqual(len(cave["sites"]), 133)
        self.assertEqual(len(cave["guards"]), 2)
        self.assertEqual(len(commit["sites"]), 2)
        self.assertEqual(len(commit["guards"]), 4)
        self.assertEqual(cave["artifact_sha256"], full["cpapp_sha256"])
        self.assertEqual(commit["artifact_sha256"], full["cpapp_sha256"])

        # Disjointness from all other FX30 designs touching cpapp-b.bin
        ddx_spans = [(0xB79DB0, 0xB79FE4), (0x723C7C, 0x723CA0), (0x825BA4, 0x825BC8)]
        for p in sorted(DES.glob("*.json")):
            if p.name.startswith("ddxbase_"):
                continue
            obj = json.loads(p.read_text(encoding="utf-8"))
            stack = [obj]
            while stack:
                cur = stack.pop()
                if isinstance(cur, dict):
                    for k in ("ram_address", "address", "addr", "va"):
                        v = cur.get(k)
                        if isinstance(v, str) and v.startswith("0x"):
                            a = int(v, 16)
                            if BASE <= a < 0x1200000:
                                ln = len(bytes.fromhex(cur["old"])) if isinstance(cur.get("old"), str) else int(cur.get("len", 4))
                                for lo, hi in ddx_spans:
                                    self.assertFalse(a < hi and a + ln > lo, f"Overlap with {p.name} at {a:#x}")
                    stack.extend(cur.values())
                elif isinstance(cur, list):
                    stack.extend(cur)

        for h in ("expected_words_ddxbase_fx30_cave_v1.h", "expected_words_ddxbase_fx30_commit_v1.h", "expected_ddxbase_check_fx30_v1.h"):
            self.assertTrue((HLP / h).is_file(), h)
        self.assertTrue((HFX / "ddxbase_check.c").is_file())
        for step in ("E15", "D16", "D17", "E16", "E17"):
            name, sha, _ = fx30_run.WRITE_STEPS[step]
            so = HFX / name
            self.assertTrue(so.is_file(), name)
            self.assertEqual(c.sha256(so.read_bytes()), sha, step)
            self.assertEqual(_elf_needed(so), ["libsencore.so"], step)

    def test_wiring_plans_verdicts_kit_options_and_launchers(self):
        self.assertEqual(fx30_apply.STEPS["ddxbase-check"], ("E15",))
        self.assertEqual(fx30_apply.STEPS["ddxbase"], ("E15", "D16", "E16"))
        self.assertEqual(fx30_apply.STEPS["ddxbase-putback"], ("E17", "D17"))
        self.assertEqual(fx30_apply.one_session_plan(fx30_apply.STEPS["ddxbase"], True), ("check", "E15", "D16", "E16"))
        self.assertEqual(fx30_apply.one_session_plan(fx30_apply.STEPS["ddxbase-putback"], True), ("check", "E17", "D17"))
        self.assertEqual(fx30_apply.one_session_plan(fx30_apply.STEPS["apply"] + fx30_apply.STEPS["ddxbase"], True)[0], "check")

        saved_which = fx30_run.WHICH
        try:
            fx30_run.WHICH = "E15"
            for verdict, want_out, want_ok in (
                ("== level 15 verdict: READY: all guards and sites stock", "READY", True),
                ("== level 15 verdict: APPLIED: all guards and sites target", "APPLIED", True),
                ("== level 15 verdict: NOT READY: guard mismatch", "NOT READY", False),
            ):
                blob = ("readcheck 1 level 15\n" + verdict + "\n== done\n").encode()
                r = fx30_run.write_result(blob)
                self.assertTrue(r["header_ok"] and r["complete"])
                self.assertEqual(r["s3"]["outcome"], want_out)
                self.assertEqual(r["s3"]["ok"], want_ok)
        finally:
            fx30_run.WHICH = saved_which

        ko = json.loads((ROOT / "desktop/kit_options.json").read_text(encoding="utf-8"))
        action_args = [tuple(a["args"]) for a in ko["actions"]]
        for want in (("ddxbase-check",), ("ddxbase",), ("ddxbase-putback",)):
            self.assertIn(want, action_args)
        self.assertIn("--ddxbase", ko["extra"])
        for name in ("ddxbase_check", "ddxbase_apply", "ddxbase_putback"):
            self.assertTrue((ROOT / "macos" / (name + ".command")).is_file(), name)
            self.assertTrue((ROOT / "windows" / (name + ".cmd")).is_file(), name)

    @unittest.skipUnless(HAS_CRYPTO, "pycryptodomex/pycryptodome not installed")
    def test_apply_cli_dry_run_and_one_session_selftest(self):
        for args in (
            ["ddxbase-check", "--dry-run"],
            ["ddxbase-check", "--selftest"],
            ["ddxbase", "--selftest"],
            ["ddxbase-putback", "--selftest"],
            ["apply", "--ddxbase", "--dry-run"],
            ["apply", "--ddxbase", "--selftest"],
            ["apply", "--57", "--ddxbase", "--dry-run"],
            ["putback", "--ddxbase", "--dry-run"],
            ["putback", "--57", "--ddxbase", "--dry-run"],
        ):
            r = subprocess.run([sys.executable, "-I", "-B", str(CT6 / "fx30_apply.py")] + args,
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, f"{args}: {r.stdout}\n{r.stderr}")

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_elf_emulation_full_lifecycle(self):
        cave = json.loads((DES / "ddxbase_fx30_cave_v1.json").read_text(encoding="utf-8"))
        commit = json.loads((DES / "ddxbase_fx30_commit_v1.json").read_text(encoding="utf-8"))
        cp_path = _find_cpapp()
        if cp_path is not None:
            stock = cp_path.read_bytes()
            self.assertEqual(hashlib.sha256(stock).hexdigest(), cave["artifact_sha256"])
        else:
            max_end = max(int(e["ram_address"], 16) + 16 for e in cave["sites"] + cave["guards"] + commit["sites"] + commit["guards"])
            buf = bytearray(((max_end - BASE + 0x1FFF) & ~0xFFF))
            for s in cave["sites"] + commit["sites"]:
                a = int(s["ram_address"], 16) - BASE
                buf[a:a + 4] = bytes.fromhex(s["old"])
            for g in cave["guards"] + commit["guards"]:
                a = int(g["ram_address"], 16) - BASE
                b = bytes.fromhex(g["bytes"])
                buf[a:a + len(b)] = b
            stock = bytes(buf)

        e15 = HFX / fx30_run.WRITE_STEPS["E15"][0]
        d16 = HFX / fx30_run.WRITE_STEPS["D16"][0]
        d17 = HFX / fx30_run.WRITE_STEPS["D17"][0]
        e16 = HFX / fx30_run.WRITE_STEPS["E16"][0]
        e17 = HFX / fx30_run.WRITE_STEPS["E17"][0]

        ram = bytearray(stock)
        # 1. Read-only check on stock
        out, _ = _run_check_elf(e15, ram)
        self.assertIn("verdict: READY: all guards and sites stock", out)
        self.assertEqual(bytes(ram), stock)

        # 2. Apply cave (D16) -> 133 writes, E15 flags partial
        out, st = _run_write_elf(d16, ram)
        self.assertIn("DONE: every site holds the target bytes (apply)", out)
        self.assertEqual(len(st["writes"]), 133)
        out_p, _ = _run_check_elf(e15, ram)
        self.assertIn("NOT READY: partial or foreign state", out_p)

        # 3. Apply commit (E16) -> 2 atomic 4-byte-aligned writes at 0x723c8c and 0x825bb4
        out, st = _run_write_elf(e16, ram)
        self.assertIn("DONE: every site holds the target bytes (apply)", out)
        self.assertEqual(len(st["writes"]), 2)
        self.assertEqual(st["writes"][0], (0x723C8C & ~63, list(range(0x723C8C & 63, (0x723C8C & 63) + 4))))
        self.assertEqual(st["writes"][1], (0x825BB4 & ~63, list(range(0x825BB4 & 63, (0x825BB4 & 63) + 4))))

        # 4. E15 reports APPLIED and exact patched image matches design JSONs
        out, _ = _run_check_elf(e15, ram)
        self.assertIn("verdict: APPLIED: all guards and sites target", out)
        expected_applied = bytearray(stock)
        for s in cave["sites"] + commit["sites"]:
            a = int(s["ram_address"], 16) - BASE
            expected_applied[a:a + 4] = bytes.fromhex(s["new"])
        self.assertEqual(bytes(ram), bytes(expected_applied))

        # 5. Idempotency: re-running D16 and E16 writes 0 bytes
        out_d, st_d = _run_write_elf(d16, ram)
        out_e, st_e = _run_write_elf(e16, ram)
        self.assertEqual(len(st_d["writes"]), 0)
        self.assertEqual(len(st_e["writes"]), 0)
        self.assertIn("NOTHING TO DO", out_d)
        self.assertIn("NOTHING TO DO", out_e)

        # 6. Putback: E17 FIRST (2 writes), then D17 (133 writes) -> bit-exact stock restored
        out, st = _run_write_elf(e17, ram)
        self.assertIn("DONE: every site holds the target bytes (put back)", out)
        self.assertEqual(len(st["writes"]), 2)
        out, st = _run_write_elf(d17, ram)
        self.assertIn("DONE: every site holds the target bytes (put back)", out)
        self.assertEqual(len(st["writes"]), 133)
        self.assertEqual(bytes(ram), stock)
        out, _ = _run_check_elf(e15, ram)
        self.assertIn("verdict: READY: all guards and sites stock", out)

        # 7. Guard-flip & site-flip refusals across all 4 write ELFs (0 writes!)
        for so, doc, base_img in (
            (d16, cave, stock),
            (e16, commit, stock),
            (e17, commit, bytes(expected_applied)),
            (d17, cave, bytes(expected_applied)),
        ):
            for g in doc["guards"]:
                ga = int(g["ram_address"], 16) - BASE
                for off in (0, 7, 15):
                    bad = bytearray(base_img)
                    bad[ga + off] ^= 0x01
                    snap = bytes(bad)
                    o, s = _run_write_elf(so, bad)
                    self.assertEqual(len(s["writes"]), 0)
                    self.assertEqual(bytes(bad), snap)
                    self.assertIn("nothing is written", o)
            for s_row in doc["sites"][:3] + doc["sites"][-1:]:
                sa = int(s_row["ram_address"], 16) - BASE
                bad = bytearray(base_img)
                bad[sa] ^= 0xFF
                snap = bytes(bad)
                o, s = _run_write_elf(so, bad)
                self.assertEqual(len(s["writes"]), 0)
                self.assertEqual(bytes(bad), snap)
                self.assertIn("nothing is written", o)

        # 8. Readback-failure rollbacks restore bit-exact state
        for so, base_img, fail_pts in (
            (d16, stock, (1, 66, 133)),
            (e16, stock, (1, 2)),
            (e17, bytes(expected_applied), (1, 2)),
            (d17, bytes(expected_applied), (1, 66, 133)),
        ):
            for k in fail_pts:
                bad = bytearray(base_img)
                o, _ = _run_write_elf(so, bad, fail_readback_after=k)
                self.assertEqual(bytes(bad), base_img)
                self.assertTrue("put back" in o or "rolled" in o or "did not stick" in o, o)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_arm32_thumb2_cpapp_end_to_end(self):
        cp_path = _find_cpapp()
        if cp_path is None:
            self.skipTest("FX30 6.01 cpapp-b.bin not present (set FX30_CPAPP_B to enable real-firmware ARM32 emulation)")
        stock = cp_path.read_bytes()
        full = json.loads((DES / "ddxbase_fx30_v1.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(stock).hexdigest(), full["cpapp_sha256"])

        # Patch RAM using the ACTUAL compiled AArch64 ELFs (D16, then E16)!
        ram = bytearray(stock)
        _run_write_elf(HFX / fx30_run.WRITE_STEPS["D16"][0], ram)
        cave_only = bytes(ram)
        _run_write_elf(HFX / fx30_run.WRITE_STEPS["E16"][0], ram)
        patched = bytes(ram)

        # 1. Stock 16:9 movie modes -> fast-DMA untouched, 1 lookup only (all 5 modes L+R)
        for dm in FX30_OG_MODES:
            for ch in (1, 2):
                tr, got, exp = _run_thumb_ddx(patched, dm, FX30_STOCK_H, ch)
                self.assertTrue(tr["cave_entered"] and tr["fast_dma_called"] and not tr["mismatch_called"])
                self.assertEqual(tr["lookup_calls"], 1)
                self.assertEqual(got, exp)

        # 2. Unpatched open gate -> reproduces Left shift (-132x, -406y) + Right 100% dropout!
        tr_l, got_l, exp_l = _run_thumb_ddx(stock, 0x08C0, FX30_OG_H, 1)
        self.assertTrue(tr_l["mismatch_called"] and not tr_l["cave_entered"])
        self.assertNotEqual(got_l, exp_l)
        tr_r, got_r, exp_r = _run_thumb_ddx(stock, 0x08C0, FX30_OG_H, 2)
        self.assertTrue(tr_r["mismatch_called"] and not tr_r["cave_entered"])
        self.assertEqual(got_r, [])
        self.assertTrue(len(exp_r) > 0)

        # 3. Cave-only (before E16 commit) -> cave unreachable
        tr, _, _ = _run_thumb_ddx(cave_only, 0x08C0, FX30_OG_H, 1)
        self.assertFalse(tr["cave_entered"])

        # 4. Patched open gate (y=94 v2/v2b/5.7K & y=96 v1, all 5 drive modes, L+R) -> BASE redirect, exact pixels!
        for y_off in (94, 96):
            for dm in FX30_OG_MODES:
                for ch in (1, 2):
                    tr, got, exp = _run_thumb_ddx(patched, dm, FX30_OG_H, ch, rect_y_override=y_off)
                    self.assertTrue(tr["cave_entered"] and tr["mismatch_called"] and not tr["fast_dma_called"])
                    self.assertEqual(tr["lookup_calls"], 2)
                    self.assertEqual(got, exp)

        # 5. Flip H / Flip V combinations
        for fh, fv in ((1, 0), (0, 1), (1, 1)):
            tr, got, exp = _run_thumb_ddx(patched, 0x08C0, FX30_OG_H, 1, flip_h=fh, flip_v=fv)
            self.assertEqual(tr["lookup_calls"], 2)
            self.assertEqual(got, exp)

        # 6. Factory-only BASE (no user Pixel Mapping)
        tr_f, got_f, _ = _run_thumb_ddx(patched, 0x08C0, FX30_OG_H, 1, include_base_user=False)
        lx, lw = FX30_SLICES[1]
        exp_f = sorted(set((x, y) for (x, y) in FX30_FACTORY_PIXELS if lx <= x < lx + lw and FX30_OG_Y <= y < FX30_OG_Y + FX30_OG_H))
        self.assertEqual(tr_f["lookup_calls"], 2)
        self.assertEqual(got_f, exp_f)

        # 7. Untouched modes: Active stock (2624), 0x0830 (3164), stills 0xA000 (4128) -> fast-DMA (1 lookup)
        for dm, h in ((0x2820, 2624), (0x28C0, 2624), (0x28D0, 2624), (0x0830, 3164), (0xA000, 4128)):
            tr_u, got_u, exp_u = _run_thumb_ddx(patched, dm, h, 1)
            self.assertTrue(tr_u["cave_entered"] and tr_u["fast_dma_called"])
            self.assertEqual(tr_u["lookup_calls"], 1)
            self.assertEqual(got_u, exp_u)

        # 8. Missing BASE fallback -> graceful fallback without crash
        tr_nb, _, _ = _run_thumb_ddx(patched, 0x08C0, FX30_OG_H, 1, include_base_factory=False, include_base_user=False)
        self.assertEqual(tr_nb["lookup_calls"], 2)
        self.assertTrue(tr_nb["mismatch_called"])

        # 9. DDX disabled -> fast pass-through
        tr_off, got_off, _ = _run_thumb_ddx(patched, 0x08C0, FX30_OG_H, 1, ddx_disabled=True)
        self.assertEqual(tr_off["lookup_calls"], 1)
        self.assertEqual(got_off, [])

        # 10. Without Cave 2 (only Cave 1 commit at 0x825bb4): BASE redirect misses 100% of pixels by 2px!
        no_shift = bytearray(patched)
        no_shift[0x723C8C - BASE:0x723C90 - BASE] = stock[0x723C8C - BASE:0x723C90 - BASE]
        for ch in (1, 2):
            tr_ns, got_ns, exp_ns = _run_thumb_ddx(bytes(no_shift), 0x08C0, FX30_OG_H, ch)
            self.assertTrue(tr_ns["cave_entered"] and tr_ns["mismatch_called"])
            self.assertTrue(len(exp_ns) > 0 and set(got_ns).isdisjoint(set(exp_ns)))

        # 11. Sub-quad stress tests: all 4 phases, split within one quad, merge across adjacent quads,
        # exact boundaries on Left & Right, y < 94 skipped, x_off % 4 == 0 pass-through, rem in {1, 3}
        stress_factory = [
            (130, 20), (600, 20),                                           # y < 94: skipped cleanly
            (133, 500), (134, 500), (3437, 500), (3438, 500),               # Left boundary (x_off=134, w=3304 -> [134..3437])
            (2781, 600), (2782, 600), (6109, 600), (6110, 600),             # Right boundary (x_off=2782, w=3328 -> [2782..6109])
            (500, 1000), (502, 1000),                                       # same BASE quad splits into (q=124, b=2) & (q=125, b=0)
            (503, 1200), (504, 1200),                                       # two BASE quads merge into single output quad 125!
            (800, 1500), (801, 1500), (802, 1500), (803, 1500),             # all 4 sub-quad phases on same row
        ]
        stress_user = [
            (501, 1200),                                                    # user list adjacent to factory
            (3100, 2500), (3101, 2500), (3102, 2500), (3103, 2500),
        ]
        for ch in (1, 2):
            tr_s, got_s, exp_s = _run_thumb_ddx(patched, 0x08C0, FX30_OG_H, ch,
                                                factory_pixels=stress_factory, user_pixels=stress_user)
            self.assertEqual(got_s, exp_s)
        for rx_ov in (132, 133, 135):
            tr_r, got_r2, exp_r2 = _run_thumb_ddx(patched, 0x08C0, FX30_OG_H, 1, rect_x_override=rx_ov,
                                                  factory_pixels=stress_factory, user_pixels=stress_user)
            # Only require interior pixels if rect_x % 4 != 2 where Q0 truncation includes up to 3px before rect_x
            interior = [p for p in exp_r2 if rx_ov + 4 <= p[0] < rx_ov + 3304 - 4]
            self.assertTrue(set(interior).issubset(set(got_r2)), f"rx={rx_ov}: {interior} vs {got_r2}")

        # 12. Reverse putback via compiled AArch64 ELFs (E17 then D17) restores bit-exact stock cpapp-b.bin
        _run_write_elf(HFX / fx30_run.WRITE_STEPS["E17"][0], ram)
        _run_write_elf(HFX / fx30_run.WRITE_STEPS["D17"][0], ram)
        self.assertEqual(bytes(ram), stock)


if __name__ == "__main__":
    unittest.main()
