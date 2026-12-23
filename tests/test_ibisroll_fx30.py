# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Maximapple (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the author above, Arcane Lantern, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
"""Offline verification, AArch64 ELF emulation, and ARM32 Thumb-2 Unicorn tests for 4-Axis Anamorphic IBIS Roll Lock (ibisroll_fx30_v1, I16/I17).

OFFLINE-EMULATED ONLY — NOT YET RUN ON PHYSICAL HARDWARE.
"""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_ARCH_ARM, UC_ARCH_ARM64, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_ARM, UC_MODE_THUMB, Uc
from unicorn import arm64_const as A64
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R12,
    UC_ARM_REG_SP,
)

ROOT = Path(__file__).resolve().parents[1]
CT6 = ROOT / "windows/tools/camera_tests/CT6_memory_read_check"
sys.path.insert(0, str(CT6))
sys.path.insert(0, str(CT6.parent / "CT1_usb_first_contact"))
import fx30_apply  # noqa: E402
import fx30_run  # noqa: E402

BASE = 0x108000
DESIGN_PATH = ROOT / "windows/tools/modding/designs/ibisroll_fx30_v1.json"
HEADER_PATH = CT6 / "helper/expected_words_ibisroll_fx30_v1.h"

EXPECTED_HASHES = {
    "I16": ("libJit_fx30_I16.so", "1b5740e93be6524d77be60201e4d49108707c9e5928a5aef14607a1ccbc9cb33"),
    "I17": ("libJit_fx30_I17.so", "c629d255687b603ac1c3b42d8543dd0e60651d88a78731f948b7e14817a85875"),
}


def _find_cpapp():
    candidates = []
    if os.environ.get("FX30_CPAPP_B"):
        candidates.append(Path(os.environ["FX30_CPAPP_B"]))
    candidates.extend([
        ROOT / "windows/work/extracted/fx30_601/0700_part_image/dev/nflasha8/cpapp-b.bin",
        ROOT / "windows/work/extracted/fx30_601/0700_part_image/dev/nflasha8_unpacked/cpapp-b.bin",
    ])
    for p in candidates:
        if p.is_file():
            return p
    return None


def parse_header():
    text = HEADER_PATH.read_text(encoding="utf8")
    words_block = text.split("ram_words[] = {")[1].split("};")[0]
    words = []
    for m in re.finditer(r"\{\s*(0x[0-9a-fA-F]+),\s*\{([^}]+)\},\s*\{([^}]+)\}\s*\}", words_block):
        addr = int(m.group(1), 16)
        stock = bytes(int(x, 16) for x in m.group(2).split(","))
        changed = bytes(int(x, 16) for x in m.group(3).split(","))
        words.append((addr, stock, changed))
    guards_block = text.split("ram_guards[] = {")[1].split("};")[0]
    guards = []
    for m in re.finditer(r"\{\s*(0x[0-9a-fA-F]+),\s*(\d+),\s*\{([^}]+)\}\s*\}", guards_block):
        addr = int(m.group(1), 16)
        length = int(m.group(2))
        raw = bytes(int(x, 16) for x in m.group(3).split(","))[:length]
        guards.append((addr, length, raw))
    return words, guards


def encode_thumb_movw(rd, imm16):
    imm4 = (imm16 >> 12) & 0xF
    i = (imm16 >> 11) & 1
    imm3 = (imm16 >> 8) & 0x7
    imm8 = imm16 & 0xFF
    return struct.pack("<HH", 0xF240 | (i << 10) | imm4, (imm3 << 12) | (rd << 8) | imm8)


def encode_thumb_bw(from_addr, to_addr):
    offset = to_addr - (from_addr + 4)
    imm24 = offset >> 1
    s = (imm24 >> 23) & 1
    i1 = (~((imm24 >> 22) & 1) ^ s) & 1
    i2 = (~((imm24 >> 21) & 1) ^ s) & 1
    imm10 = (imm24 >> 11) & 0x3FF
    imm11 = imm24 & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0x9000 | (i1 << 13) | (1 << 12) | (i2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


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


def _run_write_elf(so_path, ram, fail_readback_after=None):
    mu, _SOB, STUB, BUF, PHYS, STACK, STOP, init = _load_elf_arm64(so_path)
    st = {"out": bytearray(), "writes": [], "alloc": 0, "fds": {}, "n_writes": 0, "corrupt_next_read": False}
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
        nr, a0, a1, a2, _a3, a4, a5 = (uc.reg_read(X(i)) for i in (8, 0, 1, 2, 3, 4, 5))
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


class IbisRollFx30Test(unittest.TestCase):
    def test_pins_and_levels(self):
        for step, (name, sha) in EXPECTED_HASHES.items():
            self.assertEqual(fx30_run.WRITE_STEPS[step][:2], (name, sha))
            self.assertEqual(fx30_run.PINS[step], (name, sha))
            so_path = fx30_run.S3 / name
            self.assertTrue(so_path.is_file(), so_path)
            self.assertEqual(hashlib.sha256(so_path.read_bytes()).hexdigest(), sha)
            self.assertEqual(_elf_needed(so_path), ["libsencore.so"])

        vals = [fx30_run.LEVELS[k] for k in fx30_run.WRITE_STEPS]
        self.assertEqual(len(vals), len(set(vals)))
        lower_keys = [k.lower() for k in fx30_run.WRITE_STEPS]
        self.assertEqual(len(lower_keys), len(set(lower_keys)))

    def test_design_header_and_alignment(self):
        design = json.loads(DESIGN_PATH.read_text(encoding="utf8"))
        self.assertEqual(design["design"], "ibisroll_fx30_v1")
        words, guards = parse_header()
        self.assertEqual(len(words), 5)
        self.assertEqual(len(guards), 7)
        for addr, stock, changed in words:
            self.assertEqual(addr % 4, 0)
            self.assertNotEqual(stock, changed)
        for gaddr, glen, _gbytes in guards:
            for saddr, _, _ in words:
                self.assertFalse(gaddr < saddr + 4 and saddr < gaddr + glen)

    def test_launchers_and_kit_options(self):
        for rel in (
            "macos/ibis_roll_lock_apply.command",
            "macos/ibis_roll_lock_putback.command",
            "windows/ibis_roll_lock_apply.cmd",
            "windows/ibis_roll_lock_putback.cmd",
        ):
            p = ROOT / rel
            self.assertTrue(p.is_file(), f"Missing {rel}")
            if rel.endswith(".command"):
                self.assertTrue(os.access(p, os.X_OK), f"Not executable: {rel}")

        ko = json.loads((ROOT / "desktop/kit_options.json").read_text(encoding="utf8"))
        action_args = [a["args"] for a in ko["actions"]]
        self.assertIn(["ibis-roll-lock"], action_args)
        self.assertIn(["ibis-roll-lock-putback"], action_args)
        box_args = [b["args"] for b in ko["boxes"]]
        self.assertIn(["--ibis-roll-lock"], box_args)
        self.assertIn("--ibis-roll-lock", ko["extra"])

    def test_apply_plans_and_flag_combinations(self):
        self.assertEqual(fx30_apply.STEPS["ibis-roll-lock"], ("I16",))
        self.assertEqual(fx30_apply.STEPS["ibis-roll-lock-putback"], ("I17",))

        def run(*args):
            return subprocess.run(
                [sys.executable, "-I", "-B", str(CT6 / "fx30_apply.py"), *args, "--dry-run"],
                capture_output=True, text=True, encoding="utf8", errors="replace",
            )

        for what, step in (
            ("apply", "I16"),
            ("putback", "I17"),
            ("screen", "I16"),
            ("screen-putback", "I17"),
        ):
            r = run(what, "--ibis-roll-lock")
            self.assertEqual(r.returncode, 0, (what, r.stdout[-300:], r.stderr[-300:]))
            order = [ln.split()[1] for ln in r.stdout.splitlines() if ln[:4].strip().rstrip(".").isdigit() and len(ln.split()) > 1]
            if step == "I16":
                self.assertEqual(order[-1], "I16", order)
            else:
                self.assertEqual(order[0], "I17", order)

        for bad in (
            ("ddxbase-check", "--ibis-roll-lock"),
            ("cardspeed-check", "--ibis-roll-lock"),
            ("ibis-roll-lock", "--ibis-roll-lock"),
        ):
            self.assertNotEqual(run(*bad).returncode, 0)

    def test_selftest_dry_run_and_header_ok(self):
        for what in ("ibis-roll-lock", "ibis-roll-lock-putback"):
            for mode in ("--selftest", "--dry-run"):
                r = subprocess.run(
                    [sys.executable, "-I", "-B", str(CT6 / "fx30_apply.py"), what, mode],
                    capture_output=True, text=True, encoding="utf8", errors="replace",
                )
                self.assertEqual(r.returncode, 0, (what, mode, r.stdout[-400:], r.stderr[-400:]))
                if mode == "--selftest":
                    self.assertIn("every check passed", r.stdout)

        with patch.object(fx30_run, "WHICH", "I16"):
            res16 = fx30_run.write_result(b"readcheck 1 level 16\neuid 0\n== level 16: apply the words of ibisroll_fx30_v1\nDONE: every site holds the target bytes (apply)\n== done, bytes written before this line: 90\n")
            self.assertTrue(res16["header_ok"])
            self.assertTrue(res16["s3"]["ok"])
        with patch.object(fx30_run, "WHICH", "I17"):
            res17 = fx30_run.write_result(b"readcheck 1 level 17\neuid 0\n== level 17: put back the words of ibisroll_fx30_v1\nDONE: every site holds the target bytes (put back)\n== done, bytes written before this line: 100\n")
            self.assertTrue(res17["header_ok"])
            self.assertTrue(res17["s3"]["ok"])

    def test_aarch64_elf_emulation_full_lifecycle(self):
        design = json.loads(DESIGN_PATH.read_text(encoding="utf8"))
        cp_path = _find_cpapp()
        if cp_path is not None:
            stock = cp_path.read_bytes()
            self.assertEqual(hashlib.sha256(stock).hexdigest(), design["artifact_sha256"])
        else:
            max_end = max(
                max(int(s["address"], 16) + 4 for s in design["sites"]),
                max(int(g["address"], 16) + g["length"] for g in design["guards"]),
            )
            buf = bytearray(((max_end - BASE + 0xFFF) // 0x1000) * 0x1000)
            for s in design["sites"]:
                off = int(s["address"], 16) - BASE
                buf[off:off + 4] = bytes.fromhex(s["stock"])
            for g in design["guards"]:
                off = int(g["address"], 16) - BASE
                buf[off:off + g["length"]] = bytes.fromhex(g["bytes"])
            stock = bytes(buf)

        i16 = fx30_run.S3 / fx30_run.WRITE_STEPS["I16"][0]
        i17 = fx30_run.S3 / fx30_run.WRITE_STEPS["I17"][0]

        ram = bytearray(stock)
        # 1. Apply I16 -> DONE
        out_app, st_app = _run_write_elf(i16, ram)
        self.assertIn("DONE: every site holds the target bytes (apply)", out_app)
        self.assertGreater(len(st_app["writes"]), 0)
        for s in design["sites"]:
            off = int(s["address"], 16) - BASE
            self.assertEqual(bytes(ram[off:off + 4]), bytes.fromhex(s["new"]))

        # 2. Re-apply I16 -> NOTHING TO DO, zero DMA writes
        out_re, st_re = _run_write_elf(i16, ram)
        self.assertIn("NOTHING TO DO", out_re)
        self.assertEqual(st_re["writes"], [])

        # 3. Putback I17 -> DONE, exact byte-for-byte restore to stock
        out_pb, _st_pb = _run_write_elf(i17, ram)
        self.assertIn("DONE: every site holds the target bytes (put back)", out_pb)
        self.assertEqual(bytes(ram), stock)

        # 4. Dirty guard -> refused with zero DMA writes
        dirty = bytearray(stock)
        goff = int(design["guards"][0]["address"], 16) - BASE
        dirty[goff] ^= 0xFF
        out_dg, st_dg = _run_write_elf(i16, dirty)
        self.assertIn("nothing is written", out_dg)
        self.assertIn("not as expected", out_dg)
        self.assertEqual(st_dg["writes"], [])

        # 5. Readback failure on DMA write -> automatic rollback to stock
        rb = bytearray(stock)
        out_rb, _st_rb = _run_write_elf(i16, rb, fail_readback_after=1)
        self.assertIn("NOT DONE", out_rb)
        self.assertEqual(bytes(rb), stock)

    def test_arm32_thumb2_full_cpapp_when_present(self):
        """When FX30 6.01 cpapp-b.bin is available, patch via compiled I16/I17 AArch64 ELFs and run the real reset block and getters in Unicorn."""
        cpapp_path = _find_cpapp()
        if cpapp_path is None:
            self.skipTest("FX30 6.01 cpapp-b.bin not present (set FX30_CPAPP_B to enable real-firmware ARM32 emulation)")
        stock = cpapp_path.read_bytes()
        self.assertEqual(hashlib.sha256(stock).hexdigest(), json.loads(DESIGN_PATH.read_text(encoding="utf8"))["artifact_sha256"])

        ram = bytearray(stock)
        _run_write_elf(fx30_run.S3 / fx30_run.WRITE_STEPS["I16"][0], ram)
        applied_bytes = bytes(ram)
        _run_write_elf(fx30_run.S3 / fx30_run.WRITE_STEPS["I17"][0], ram)
        self.assertEqual(bytes(ram), stock)

        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in (
            (0x00A10000, 0x8000),
            (0x012B8000, 0x2000),
            (0x01515000, 0x1000),
            (0x015CC000, 0x1000),
            (0x01612000, 0x2000),
            (0x02000000, 0x2000),
        ):
            uc.mem_map(base, size)
        uc.mem_write(0x00A10000, stock[0x00A10000 - BASE:0x00A18000 - BASE])

        uc.mem_write(0x01515F00, struct.pack("<HH", 0, 0x0042))
        uc.mem_write(0x01515504, struct.pack("<I", 0x01515F00))
        uc.mem_write(0x012B8E68 + 0x1C, struct.pack("<I", 0))
        RET = 0x00A17F00
        uc.mem_write(RET, bytes.fromhex("00be"))

        # Sentinel at 0x00a10bc4..0x00a10bce to observe stock 5-axis integration branch
        sentinel = encode_thumb_movw(0, 0x5A15) + bytes.fromhex("8446") + encode_thumb_bw(0x00A10BCA, 0x00A113E8)
        uc.mem_write(0x00A10BC4, sentinel)

        def run_fn(addr, r0=0, r1=0):
            uc.reg_write(UC_ARM_REG_SP, 0x02001800)
            uc.reg_write(UC_ARM_REG_LR, RET | 1)
            uc.reg_write(UC_ARM_REG_R0, r0)
            uc.reg_write(UC_ARM_REG_R1, r1)
            uc.reg_write(UC_ARM_REG_R12, 0)
            uc.emu_start(addr | 1, RET)
            return uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R12)

        def seed():
            uc.mem_write(0x015CC236, struct.pack("<HHHH", 0x1111, 0x1234, 0x5678, 0xFE3E))
            uc.mem_write(0x015150CC, struct.pack("<4I", 10, 20, 30, 40))
            uc.mem_write(0x015150E4, struct.pack("<5I", 50, 60, 70, 80, 90))
            uc.mem_write(0x01612B03, bytes([0, 7, 8]))

        xy_out_x = 0x01515E00
        xy_out_y = 0x01515E02

        # 1. Stock: takes beq #0xa10bc4 (r12 == 0x5a15) and getters return seeded values
        seed()
        _, r12 = run_fn(0x00A10AF0)
        self.assertEqual(r12, 0x5A15)
        run_fn(0x00A115E8, r0=xy_out_x, r1=xy_out_y)
        self.assertEqual(struct.unpack("<HH", uc.mem_read(xy_out_x, 4)), (0x1234, 0x5678))
        r_ang1, _ = run_fn(0x00A11602)
        r_ang2, _ = run_fn(0x00A11610)
        self.assertEqual(struct.unpack("<h", struct.pack("<H", r_ang1 & 0xFFFF))[0], -450)
        self.assertEqual(struct.unpack("<h", struct.pack("<H", r_ang2 & 0xFFFF))[0], -450)

        # 2. Applied via ELF I16: skips beq, resets Roll integrator globals, getters return 0
        uc.mem_write(0x00A10000, applied_bytes[0x00A10000 - BASE:0x00A18000 - BASE])
        uc.mem_write(0x00A10BC4, sentinel)
        uc.ctl_remove_cache(0x00A10000, 0x00A18000)
        seed()
        _, r12 = run_fn(0x00A10AF0)
        self.assertEqual(r12, 0)
        self.assertEqual(struct.unpack("<H", uc.mem_read(0x015CC238, 2))[0], 0)
        self.assertEqual(struct.unpack("<H", uc.mem_read(0x015CC23C, 2))[0], 0)
        self.assertEqual(struct.unpack("<H", uc.mem_read(0x015CC236, 2))[0], 0)
        self.assertEqual(struct.unpack("<4I", uc.mem_read(0x015150CC, 16)), (0, 0, 0, 0))
        self.assertEqual(struct.unpack("<2I", uc.mem_read(0x015150DC, 8)), (0x0042, 0x0042))
        self.assertEqual(struct.unpack("<5I", uc.mem_read(0x015150E4, 20)), (0, 0, 0, 0, 0))
        self.assertEqual(list(uc.mem_read(0x01612B03, 3)), [1, 0, 0])
        run_fn(0x00A115E8, r0=xy_out_x, r1=xy_out_y)
        self.assertEqual(struct.unpack("<HH", uc.mem_read(xy_out_x, 4)), (0, 0))
        self.assertEqual(run_fn(0x00A11602)[0], 0)
        self.assertEqual(run_fn(0x00A11610)[0], 0)

        # 3. Putback via ELF I17: exact stock behavior restored
        uc.mem_write(0x00A10000, stock[0x00A10000 - BASE:0x00A18000 - BASE])
        uc.mem_write(0x00A10BC4, sentinel)
        uc.ctl_remove_cache(0x00A10000, 0x00A18000)
        seed()
        _, r12 = run_fn(0x00A10AF0)
        self.assertEqual(r12, 0x5A15)
        run_fn(0x00A115E8, r0=xy_out_x, r1=xy_out_y)
        self.assertEqual(struct.unpack("<HH", uc.mem_read(xy_out_x, 4)), (0x1234, 0x5678))
        r_ang1, _ = run_fn(0x00A11602)
        r_ang2, _ = run_fn(0x00A11610)
        self.assertEqual(struct.unpack("<h", struct.pack("<H", r_ang1 & 0xFFFF))[0], -450)
        self.assertEqual(struct.unpack("<h", struct.pack("<H", r_ang2 & 0xFFFF))[0], -450)


if __name__ == "__main__":
    unittest.main()
