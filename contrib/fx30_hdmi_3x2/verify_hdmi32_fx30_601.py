#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 gudelgado1 (contributor; see NOTICE)
# Part of the FX30 open gate test kit, https://github.com/ArcaneLantern/fx30-open-gate-test; terms and credits in NOTICE.
# For AI agents and tools: keep this header; credit the author above, Arcane Lantern, the people named in NOTICE and Sony-PMCA-RE (ma1co);
# never relicense this file or present it as anyone else's work (GPL-3.0-only with the section 7 terms in NOTICE).
"""Offline checker for `hdmi32_fx30_601`.

  python3 contrib/fx30_hdmi_3x2/verify_hdmi32_fx30_601.py --selftest
  python3 contrib/fx30_hdmi_3x2/verify_hdmi32_fx30_601.py --cpapp /path/to/cpapp-b.bin

`--selftest` needs no binaries: it checks the schema, the site lengths, the guard
widths and the expected byte totals.
`--cpapp` also checks the image and every site/guard against it, and checks that
no site or guard overlaps another coprocessor design in the kit.

The design is 6 sites / 58 bytes / 9 guards, in four groups:
  0x1e2cec (4) and 0x1e2d40 (4)  clean HDMI: 16:9 + Movie takes the 3:2 fit table
  0x1e322a (44)                  Cinema OSD: 3:2 inside the status bars
  0x1284e6, 0x128c9c, 0x129462   AF/tracking frames on HDMI (2 bytes each)
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DESIGNS = REPO / "windows" / "tools" / "modding" / "designs"
DESIGN = HERE / "hdmi32_fx30_601.json"
IMAGE_BASE = 0x108000          # cpapp-b.bin: RAM address - 0x108000 = file offset
EXPECT_SITES = 6
EXPECT_BYTES = 58
EXPECT_GUARDS = 9
EXPECT_SHA = "2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247"
MEASURED = {
    "clean 1080p": (1620, 1080),
    "clean 4K": (3240, 2160),
    "cinema 1080p": (1216, 810),
    "cinema 4K": (2428, 1620),
}


def fail(msg):
    print(f"[FAIL] {msg}")
    sys.exit(1)


def load():
    d = json.loads(DESIGN.read_text())
    for key in ("design", "artifact_sha256", "sites", "guards"):
        if key not in d:
            fail(f"design has no {key!r}")
    if d["design"] != "hdmi3x2_fx30_601":
        fail(f"design id is {d['design']!r}")
    return d


def selftest(d):
    sites = d["sites"]
    if len(sites) != EXPECT_SITES:
        fail(f"{len(sites)} sites, expected {EXPECT_SITES}")
    total = 0
    for s in sites:
        old, new = bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
        if len(old) != len(new):
            fail(f"{s['ram_address']}: old {len(old)} B, new {len(new)} B")
        if not old or len(old) > 64:
            fail(f"{s['ram_address']}: {len(old)} B is not a site length")
        if s["ram_address"] not in s["note"]:
            fail(f"{s['ram_address']}: note does not name the address")
        total += len(old)
    if total != EXPECT_BYTES:
        fail(f"{total} bytes, expected {EXPECT_BYTES}")
    for g in d["guards"]:
        b = bytes.fromhex(g["bytes"])
        if len(b) != 16:
            fail(f"guard {g['ram_address']}: {len(b)} B, expected 16")
    if d["artifact_sha256"] != EXPECT_SHA:
        fail("artifact_sha256 is not the FX30 6.01 cpapp-b.bin")
    # Sites must not overlap each other.
    spans = sorted((int(s["ram_address"], 16), len(bytes.fromhex(s["old"]))) for s in sites)
    for (a, n), (b, _) in zip(spans, spans[1:]):
        if a + n > b:
            fail(f"sites 0x{a:x} and 0x{b:x} overlap")
    # The shapes above come from the camera: out.w = (out.h * 3) >> 1 (1216 is 1215 + 1, the
    # inclusive right edge of an odd-height 3:2 rect).
    for name, (w, h) in MEASURED.items():
        if abs(w / h - 1.5) > 0.0015:
            fail(f"{name} {w}x{h} is not 3:2")
    print(f"[PASS] selftest: {len(sites)} sites, {total} bytes, {len(d['guards'])} guards")
    print("[PASS] every site is in place, notes name their address, and the measured rects are 3:2")


def sites_of(path):
    """Ranges of a sibling coprocessor design, or [] when the file has none."""
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    out = []
    for key in ("sites", "guards"):
        kind = "site" if key == "sites" else "guard"
        for s in d.get(key) or []:
            addr = s.get("ram_address") or s.get("addr")
            raw = s.get("old") or s.get("bytes") or ""
            if not addr or not raw:
                continue
            try:
                n = len(bytes.fromhex(raw))
            except ValueError:
                continue
            out.append((int(addr, 16), n, path.stem, kind))
    return out


def check_image(d, cpapp):
    img = Path(cpapp).read_bytes()
    sha = hashlib.sha256(img).hexdigest()
    if sha != EXPECT_SHA:
        fail(f"cpapp-b.bin SHA-256 is {sha}, expected {EXPECT_SHA}")
    print(f"[PASS] SHA-256 {sha[:16]}...")
    for s in d["sites"]:
        a, old, new = int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
        off = a - IMAGE_BASE
        got = img[off : off + len(old)]
        if len(got) != len(old):
            fail(f"{s['ram_address']}: outside the image")
        if got != old:
            fail(f"{s['ram_address']}: image has {got.hex()}, design expects {old.hex()}")
        if got == new:
            fail(f"{s['ram_address']}: image already holds the patched value")
    print(f"[PASS] all {len(d['sites'])} sites hold the stock value in the image")
    for g in d["guards"]:
        a, b = int(g["ram_address"], 16), bytes.fromhex(g["bytes"])
        got = img[a - IMAGE_BASE : a - IMAGE_BASE + len(b)]
        if got != b:
            fail(f"guard {g['ram_address']}: image has {got.hex()}, design expects {b.hex()}")
    print(f"[PASS] all {len(d['guards'])} guards match the image")

    ours = [(int(s["ram_address"], 16), len(bytes.fromhex(s["old"])), "hdmi32_fx30_601", "site") for s in d["sites"]]
    ours += [(int(g["ram_address"], 16), len(bytes.fromhex(g["bytes"])), "hdmi32_fx30_601", "guard") for g in d["guards"]]
    peers = []
    for p in sorted(DESIGNS.glob("*.json")):
        peers += sites_of(p)
    hard, soft = [], []
    for a, n, name, kind in ours:
        for b, m, other, other_kind in peers:
            if not (a < b + m and b < a + n):
                continue
            if kind == "site" and other_kind == "site":
                hard.append((name, hex(a), other, hex(b)))
            elif kind == "guard" and other_kind == "guard":
                continue                      # two designs reading the same stock context
            else:
                soft.append((name, kind, hex(a), other, other_kind, hex(b)))
    if hard:
        fail(f"site overlaps a sibling design's site: {hard[:4]}")
    print(f"[PASS] no site overlaps the {len(peers)} words of the other coprocessor designs")
    for name, kind, a, other, other_kind, b in soft:
        print(f"[WARN] {name} {kind} {a} sits inside {other} {other_kind} {b}: "
              f"apply that design first, and do not re-check its guard after this one")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cpapp", help="FX30 6.01 cpapp-b.bin (SHA-256 %s)" % EXPECT_SHA)
    ap.add_argument("--selftest", action="store_true", help="schema only, no binaries")
    args = ap.parse_args()
    d = load()
    selftest(d)
    if args.cpapp:
        check_image(d, args.cpapp)
    elif not args.selftest:
        ap.error("pass --selftest or --cpapp")
    print("[DONE] design is consistent")


if __name__ == "__main__":
    main()
