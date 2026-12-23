# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Maximapple (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the author above, Arcane Lantern, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
"""Build the FX30 6.01 4-Axis Anamorphic IBIS Roll Lock design (`ibisroll_fx30_v1`) and its C header.

  python -B windows/tools/modding/fx30/gen_fx30_ibisroll.py [--cpapp PATH]

Clean-room verified against FX30 6.01 cpapp-b.bin (load base 0x108000):
  - 0x00a14c92 / 0x00a14fe8 / 0x00a13b0c / 0x003a64e4 dispatch Roll IBIS (0x00a1044e / 0x00a10458 -> b.w 0x00a10af0)
    and 0x00a10430 calls 0x00a115e8 (get_roll_xy).
  - 0x00a10af0 is the Roll IBIS filter/integrator: at 0x00a10afe it calls 0x00a17114 ([0x012b8e68+0x1c]) and
    branches via `beq #0xa10bc4` (5ed0) at 0x00a10b04. Replacing 5ed0 with `nop` (00bf) sends every call through
    the reset path (0x00a10b06..0x00a10bc0), zeroing 0x015cc238 (Roll X), 0x015cc23c (Roll angle),
    0x015cc236, 0x015150cc..0x015150f4 (Roll filter state), and 0x01612b03..0x01612b05, then exiting
    cleanly via `b.w #0xa113e8`.
  - 0x00a115e8 (get_roll_xy) reads 0x015cc238 (ldrh r2,[r2] at 0x00a115f0) and 0x015cc23a (ldrh r0,[r0] at
    0x00a115fc). Patching them to `movs r2,#0` (0022) and `movs r0,#0` (0020) guarantees (0, 0) even if
    0x015cc23a held a residual pre-apply value.
  - 0x00a11602 (get_roll_angle_1) and 0x00a11610 (get_roll_angle_2) both execute `ldrsh.w r0,[r0]` (b0f90000)
    from 0x015cc23c. Replacing those with `mov.w r0,#0` (4ff00000) at 0x00a11608 (+2) and 0x00a11618 locks
    all Roll angle consumers to 0 while leaving Pitch/Yaw and X/Y 4-axis stabilization untouched.

100% volatile RAM-only (OFFLINE-EMULATED ONLY — NOT YET RUN ON PHYSICAL HARDWARE).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

BASE = 0x108000
EXPECTED_CPAPP_SHA256 = "2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247"

ROOT = Path(__file__).resolve().parents[4]
DESIGN_OUT = ROOT / "windows/tools/modding/designs/ibisroll_fx30_v1.json"
HEADER_OUT = ROOT / "windows/tools/camera_tests/CT6_memory_read_check/helper/expected_words_ibisroll_fx30_v1.h"

SITES_SPEC = [
    (0x00A10B04, "5ed04cf2", "00bf4cf2",
     "0x00a10b04: beq #0xa10bc4 (5ed0) -> nop (00bf); force Roll IBIS filter to run its reset block"),
    (0x00A115F0, "12880280", "00220280",
     "0x00a115f0: ldrh r2,[r2] (1288) -> movs r2,#0 (0022) in get_roll_xy (0x015cc238)"),
    (0x00A115FC, "00880880", "00200880",
     "0x00a115fc: ldrh r0,[r0] (0088) -> movs r0,#0 (0020) in get_roll_xy (0x015cc23a)"),
    (0x00A11608, "5c10b0f9", "5c104ff0",
     "0x00a1160a: ldrsh.w r0,[r0] (b0f90000) -> mov.w r0,#0 (4ff00000) in get_roll_angle_1 (aligned word at 0x00a11608)"),
    (0x00A11618, "b0f90000", "4ff00000",
     "0x00a11618: ldrsh.w r0,[r0] (b0f90000) -> mov.w r0,#0 (4ff00000) in get_roll_angle_2 (0x015cc23c)"),
]

GUARDS_SPEC = [
    (0x00A10AF4, 16, "16-byte prologue guard before 0x00a10b04 (push.w/sub/mov/bl 0xa17114/cmp r0,#0)"),
    (0x00A10B08, 16, "16-byte reset-block guard after 0x00a10b04 (zeroes 0x015cc238 and 0x015150dc)"),
    (0x00A115E0, 16, "16-byte guard before 0x00a115f0 (0x00a115e0..0x00a115f0)"),
    (0x00A115F4, 8, "8-byte guard between 0x00a115f0 and 0x00a115fc (movw/movt 0x015cc23a)"),
    (0x00A11600, 8, "8-byte guard between 0x00a115fc and 0x00a11608 (bx lr; movw/movt 0x015cc23c)"),
    (0x00A1160C, 12, "12-byte guard between 0x00a11608 and 0x00a11618 (bx lr; movw/movt 0x015cc23c)"),
    (0x00A1161C, 16, "16-byte epilogue guard after 0x00a11618 (0x00a1161c..0x00a1162c)"),
]


def resolve_cpapp(cli_path):
    candidates = []
    if cli_path:
        candidates.append(Path(cli_path))
    elif os.environ.get("FX30_CPAPP_B"):
        candidates.append(Path(os.environ["FX30_CPAPP_B"]))
    elif os.environ.get("FX30_FW_ROOT"):
        fw_dir = Path(os.environ["FX30_FW_ROOT"])
        candidates.extend([
            fw_dir / "nflasha8/cpapp-b.bin",
            fw_dir / "nflasha8_unpacked/cpapp-b.bin",
        ])
    candidates.extend([
        ROOT / "windows/work/extracted/fx30_601/0700_part_image/dev/nflasha8/cpapp-b.bin",
        ROOT / "windows/work/extracted/fx30_601/0700_part_image/dev/nflasha8_unpacked/cpapp-b.bin",
    ])
    for cand in candidates:
        if cand.is_file():
            data = cand.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            if sha != EXPECTED_CPAPP_SHA256:
                raise SystemExit(f"cpapp-b.bin sha256 mismatch at {cand}: got {sha}, expected {EXPECTED_CPAPP_SHA256}")
            return data
    raise SystemExit("FX30 6.01 cpapp-b.bin not found; pass --cpapp or set FX30_CPAPP_B / FX30_FW_ROOT")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cpapp", help="Path to FX30 6.01 cpapp-b.bin")
    args = ap.parse_args()
    cpapp = resolve_cpapp(args.cpapp)

    sites = []
    for addr, stock_hex, new_hex, note in SITES_SPEC:
        assert addr % 4 == 0, f"Unaligned site 0x{addr:08x}"
        off = addr - BASE
        actual = cpapp[off:off + 4]
        assert actual == bytes.fromhex(stock_hex), f"Site 0x{addr:08x}: got {actual.hex()}, expected {stock_hex}"
        sites.append({
            "address": f"0x{addr:08x}",
            "stock": stock_hex,
            "new": new_hex,
            "note": note,
        })

    guards = []
    for addr, length, note in GUARDS_SPEC:
        assert addr % 4 == 0, f"Unaligned guard 0x{addr:08x}"
        off = addr - BASE
        raw = cpapp[off:off + length]
        for s_addr, _, _, _ in SITES_SPEC:
            assert not (addr < s_addr + 4 and s_addr < addr + length), f"Guard 0x{addr:08x} overlaps site 0x{s_addr:08x}"
        guards.append({
            "address": f"0x{addr:08x}",
            "length": length,
            "bytes": raw.hex(),
            "note": note,
        })

    design = {
        "schema_version": 1,
        "design": "ibisroll_fx30_v1",
        "build": "fx30_601",
        "camera": "ILME-FX30 6.01",
        "title": "4-Axis Anamorphic IBIS Roll Lock (disable Roll axis; keep Pitch/Yaw/X/Y)",
        "status": "OFFLINE-EMULATED ONLY — NOT YET RUN ON PHYSICAL HARDWARE",
        "artifact": "cpapp-b.bin",
        "artifact_sha256": EXPECTED_CPAPP_SHA256,
        "load_base": f"0x{BASE:08x}",
        "persistent_writes": False,
        "sites": sites,
        "guards": guards,
    }
    DESIGN_OUT.parent.mkdir(parents=True, exist_ok=True)
    DESIGN_OUT.write_text(json.dumps(design, indent=1) + "\n", encoding="utf8")

    lines = [
        "/* Generated by windows/tools/modding/fx30/gen_fx30_ibisroll.py from modding/designs/ibisroll_fx30_v1.json (FX30 6.01). Do not edit. */",
        f"/* Words of the coprocessor's RAM tables (cpapp-b.bin 6.01): {len(sites)} site(s), {len(guards)} guard(s). */",
        '#define WORDS_DESIGN "ibisroll_fx30_v1"',
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
    ]
    for s in sites:
        sb = ", ".join(f"0x{b:02x}" for b in bytes.fromhex(s["stock"]))
        nb = ", ".join(f"0x{b:02x}" for b in bytes.fromhex(s["new"]))
        lines.append(f"    {{ 0x{int(s['address'], 16):x}, {{ {sb} }}, {{ {nb} }} }},")
    lines.extend([
        "};",
        "/* bytes beside the sites that must be as listed before anything is written */",
        "struct ram_guard { u32 address; u32 len; u8 bytes[16]; };",
        "static const struct ram_guard ram_guards[] = {",
    ])
    for g in guards:
        raw = list(bytes.fromhex(g["bytes"])) + [0] * (16 - g["length"])
        gb = ", ".join(f"0x{b:02x}" for b in raw)
        lines.append(f"    {{ 0x{int(g['address'], 16):x}, {g['length']}, {{ {gb} }} }},")
    lines.append("};")
    HEADER_OUT.write_text("\n".join(lines) + "\n", encoding="utf8")
    print(f"Wrote {DESIGN_OUT.relative_to(ROOT)} and {HEADER_OUT.relative_to(ROOT)} ({len(sites)} sites, {len(guards)} guards)")


if __name__ == "__main__":
    main()
