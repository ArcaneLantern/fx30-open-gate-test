#!/usr/bin/env python3
"""Offline checker for `og2560_gapfill_fx30_601`.

  python3 contrib/fx30_2560_gapfill/verify_og2560_gapfill_fx30_601.py --selftest
  python3 contrib/fx30_2560_gapfill/verify_og2560_gapfill_fx30_601.py --probe /path/to/fx30_57k_probe.bin

`--selftest` needs no binaries: it checks the schema, the four sites per key, the
guard widths, the totals and that no key is patched twice.
`--probe` also reads the camera probe (the AVWN chunk holds av-cam.bin from
0x380000), then checks every patch and guard against it, checks that the frame
rate of each record is 24, and checks that the kit's own 101 av-cam.bin words
reproduce from the same probe (same baseline) and that no site overlaps ours.

The design is 18 keys / 72 sites / 180 bytes / 54 guards, all `2160 -> 2560`:
  ds+0x58 (u16), pf-0x1a (u16), pf+0x18 (u32), pf+0x6c (u16) per key.
"""
import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
KIT = REPO / "windows" / "tools" / "modding" / "designs" / "ogfile2560_hs_s_fx30_v2.json"
DESIGN = HERE / "og2560_gapfill_fx30_601.json"

EXPECT_KEYS = 18
EXPECT_SITES = 72
EXPECT_BYTES = 180
EXPECT_GUARDS = 54
EXPECT_FPS = 24                      # the 24 fps table set: +0x78 == 24 (23.98p and 25p)
EXPECT_VARIANTS = {"A": 6, "B": 12}  # 102203/4/5, 102300/1/2 are A; the rest are B twins
HEIGHT_OLD = 2160
HEIGHT_NEW = 2560
PROBE_SHA = "0d2928f8f590e245feea0ac133bc8a7ec911a82a697cc6fb87a8452f92a7e8ae"


def fail(msg):
    print(f"[FAIL] {msg}")
    sys.exit(1)


def load():
    d = json.loads(DESIGN.read_text())
    for key in ("design", "patches", "guards", "source_probe", "summary"):
        if key not in d:
            fail(f"design has no {key!r}")
    if d["design"] != "og2560_gapfill_fx30_601":
        fail(f"design id is {d['design']!r}")
    return d


def key_of(note, kind):
    m = re.search(r"(?:descriptor|profile) key (\d+)", note)
    if not m:
        fail(f"{kind} patch with no key in its note: {note[:60]!r}")
    return int(m.group(1))


def records(d):
    """{key: {"ds": addr, "pf": addr, "patches": [...]}} with the addresses
    recovered from the site offsets, so a wrong site offset shows up as a
    mismatch between the four addresses."""
    out = {}
    for p in d["patches"]:
        key = key_of(p["note"], p["kind"])
        addr, n = int(p["file_off"], 16), len(bytes.fromhex(p["old"]))
        rec = out.setdefault(key, {"patches": []})
        rec["patches"].append(p)
        if p["kind"] == "A1-desc":
            if "ds" in rec and rec["ds"] != addr - 0x58:
                fail(f"key {key}: two descriptor bases")
            rec["ds"] = addr - 0x58
        elif p["kind"] == "A2-profile":
            rec.setdefault("pf_sites", []).append((addr, n))
        else:
            fail(f"key {key}: unexpected kind {p['kind']!r}")
    for key, rec in out.items():
        cands = {a + 0x1A for a, n in rec["pf_sites"] if n == 2}
        cands &= {a - 0x18 for a, n in rec["pf_sites"] if n == 4}
        cands &= {a - 0x6C for a, n in rec["pf_sites"] if n == 2} - {0}
        if len(cands) != 1:
            fail(f"key {key}: profile sites do not share one base: {sorted(hex(c) for c in cands)}")
        rec["pf"] = cands.pop()
    return out


def selftest(d):
    recs = records(d)
    if len(recs) != EXPECT_KEYS:
        fail(f"{len(recs)} keys, expected {EXPECT_KEYS}")
    if len(d["patches"]) != EXPECT_SITES:
        fail(f"{len(d['patches'])} sites, expected {EXPECT_SITES}")
    total = 0
    for p in d["patches"]:
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        if len(old) != len(new):
            fail(f"{p['file_off']}: old {len(old)} B, new {len(new)} B")
        if len(old) not in (2, 4):
            fail(f"{p['file_off']}: {len(old)} B is not a height site")
        if int.from_bytes(old, "little") != HEIGHT_OLD:
            fail(f"{p['file_off']}: old is {int.from_bytes(old, 'little')}, expected {HEIGHT_OLD}")
        if int.from_bytes(new, "little") != HEIGHT_NEW:
            fail(f"{p['file_off']}: new is {int.from_bytes(new, 'little')}, expected {HEIGHT_NEW}")
        if p["code"]:
            fail(f"{p['file_off']}: data site marked as code")
        total += len(old)
    if total != EXPECT_BYTES:
        fail(f"{total} bytes, expected {EXPECT_BYTES}")
    for g in d["guards"]:
        if len(bytes.fromhex(g["bytes"])) not in (4, 16):
            fail(f"guard {g['file_off']}: not a 4- or 16-byte window")
    if len(d["guards"]) != EXPECT_GUARDS:
        fail(f"{len(d['guards'])} guards, expected {EXPECT_GUARDS}")
    if d["summary"]["av-cam.bin"]["sites"] != len(d["patches"]):
        fail("summary does not match the patch list")
    if d["summary"]["av-cam.bin"]["bytes"] != total:
        fail("summary byte count does not match the patch list")
    # No address may be written twice, and no guard may cover a site.
    spans = sorted((int(p["file_off"], 16), len(bytes.fromhex(p["old"]))) for p in d["patches"])
    for (a, n), (b, _) in zip(spans, spans[1:]):
        if a + n > b:
            fail(f"sites 0x{a:x} and 0x{b:x} overlap")
    for g in d["guards"]:
        a, n = int(g["file_off"], 16), len(bytes.fromhex(g["bytes"]))
        for b, m in spans:
            if a < b + m and b < a + n:
                fail(f"guard 0x{a:x} covers site 0x{b:x}")
    print(f"[PASS] selftest: {len(recs)} keys, {len(d['patches'])} sites, {total} bytes, "
          f"{len(d['guards'])} guards, all 2160 -> 2560")


def read_probe(path):
    blob = Path(path).read_bytes()
    pos, base, data = 8, 0, b""
    while pos + 8 <= len(blob):
        tag = blob[pos:pos + 4]
        size = struct.unpack_from("<I", blob, pos + 4)[0]
        pay = blob[pos + 8:pos + 8 + size]
        pos += 8 + size
        if tag == b"AVWN":
            base = struct.unpack_from("<II", pay, 0)[0]
            data = pay[8:]
    if not data:
        fail(f"{path}: no AVWN chunk")
    return blob, base, data


def check_probe(d, path):
    blob, base, av = read_probe(path)
    sha = hashlib.sha256(blob).hexdigest()
    if sha != PROBE_SHA:
        fail(f"probe SHA-256 is {sha}, expected {PROBE_SHA}")
    if d["source_probe"]["sha256"] != sha:
        fail("design source_probe.sha256 does not match the probe")
    print(f"[PASS] probe SHA-256 {sha[:16]}..., av-cam.bin {hex(base)}..{hex(base + len(av))}")

    def get(addr, n):
        return av[addr - base: addr - base + n]

    recs = records(d)
    for p in d["patches"]:
        a, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        got = get(a, len(old))
        if len(got) != len(old):
            fail(f"{p['file_off']}: outside the probe window")
        if got != old:
            fail(f"{p['file_off']}: probe has {got.hex()}, design expects {old.hex()}")
        if got == new:
            fail(f"{p['file_off']}: probe already holds the patched value")
    print(f"[PASS] all {len(d['patches'])} sites read 2160 in the probe")

    for g in d["guards"]:
        a, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        if get(a, len(b)) != b:
            fail(f"guard {g['file_off']}: probe does not match")

    variants = {"A": 0, "B": 0}
    for key, rec in recs.items():
        fps = int.from_bytes(get(rec["pf"] + 0x78, 2), "little")
        if fps != EXPECT_FPS:
            fail(f"key {key}: frame rate field is {fps}, expected {EXPECT_FPS}")
        if int.from_bytes(get(rec["pf"], 4), "little") != key:
            fail(f"key {key}: the record at the recovered base holds another id")
        var = "A" if get(rec["pf"] - 0x18, 1) == b"\x00" else "B"
        variants[var] += 1
        if len(rec["patches"]) != 4:
            fail(f"key {key}: {len(rec['patches'])} sites, expected 4")
    print(f"[PASS] all {len(recs)} keys hold their id, +0x78 == {EXPECT_FPS}, "
          f"variants {variants['A']} A / {variants['B']} B")
    if variants != EXPECT_VARIANTS:
        fail(f"variant split is {variants}, expected {EXPECT_VARIANTS}")
    print(f"[PASS] all {len(d['guards'])} guards match the probe")

    kit = json.loads(KIT.read_text())
    kit_keys = {int(m.group(1)) for m in
                (re.search(r"key (\d+)", p["note"]) for p in kit["patches"] if p["binary"] == "av-cam.bin") if m}

    def occurrences(key):
        pat = struct.pack("<II", key, 0xFFFFFFFF)
        out, i = [], av.find(pat)
        while i >= 0:
            out.append(base + i)
            i = av.find(pat, i + 1)
        return out

    def profile_records(key):
        """Occurrences that carry the four height sites, i.e. a PF record and not
        the descriptor that happens to start with the same id."""
        return [a for a in occurrences(key)
                if get(a - 0x1A, 2) == b"\x70\x08"
                and get(a + 0x18, 4) == b"\x70\x08\x00\x00"
                and get(a + 0x6C, 2) == b"\x70\x08"]

    def fps_at(addr):
        return int.from_bytes(get(addr + 0x78, 2), "little")

    kit24 = {k for k in kit_keys
             if any(fps_at(a) == EXPECT_FPS for a in profile_records(k))}
    if len(kit24) != 12:
        fail(f"the kit has {len(kit24)} records of the 24 fps set, expected 12: {sorted(kit24)}")
    if kit24 & set(recs):
        fail(f"kit and this design patch the same keys: {sorted(kit24 & set(recs))}")
    if len(kit24 | set(recs)) != 30:
        fail(f"kit + design cover {len(kit24 | set(recs))} keys, expected 30")
    print(f"[PASS] keys are disjoint from the kit's {len(kit24)} of this set: "
          f"{len(kit24)} + {len(recs)} = 30/30")

    kit_hits = 0
    for p in kit["patches"]:
        if p["binary"] != "av-cam.bin":
            continue
        a, old = int(p["file_off"], 16), bytes.fromhex(p["old"])
        if base <= a and a + len(old) <= base + len(av):
            if get(a, len(old)) != old:
                fail(f"kit site {p['file_off']} does not reproduce from this probe")
            kit_hits += 1
    if kit_hits != 101:
        fail(f"{kit_hits} kit words reproduced, expected 101")
    print(f"[PASS] all {kit_hits} kit av-cam.bin words reproduce from the same probe (same baseline)")

    kit_spans = [(int(p["file_off"], 16), len(bytes.fromhex(p["old"])))
                 for p in kit["patches"] if p["binary"] == "av-cam.bin"]
    for p in d["patches"]:
        a, n = int(p["file_off"], 16), len(bytes.fromhex(p["old"]))
        for b, m in kit_spans:
            if a < b + m and b < a + n:
                fail(f"site 0x{a:x} overlaps kit site 0x{b:x}")
    print(f"[PASS] no site overlaps the kit's {len(kit_spans)} words: both can be applied in any order")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--probe", help="FX30 6.01 probe with the AVWN chunk (SHA-256 %s)" % PROBE_SHA)
    ap.add_argument("--selftest", action="store_true", help="schema only, no binaries")
    args = ap.parse_args()
    d = load()
    selftest(d)
    if args.probe:
        check_probe(d, args.probe)
    elif not args.selftest:
        ap.error("pass --selftest or --probe")
    print("[DONE] design is consistent")


if __name__ == "__main__":
    main()
