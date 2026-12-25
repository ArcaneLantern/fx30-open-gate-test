# FX30 6.01: 3840x2560 for all 30 four-K XAVC HS/S records at 23.98p and 25p (`og2560_gapfill_fx30_601`)

> **Status: this is the same four-site transformation `ogfile2560_hs_s_fx30_v2` already applies to its 12 keys,
> extended to the 18 records it leaves at 2160.** That full 30/30 set is what the `fx30_24p_4k_v1` AP helper of
> [gudelgado1/fx30-opengate-4k-pro](https://github.com/gudelgado1/fx30-opengate-4k-pro) applies on an ILME-FX30
> (6.01), next to its coprocessor helper. This contribution has not been applied to kit v2 on a camera.

Kit v2 patches 12 of the 30 mode records that the camera keeps in the 24 fps table set (`av-cam.bin` `+0x78 == 24`).
The 30 fps set is complete (14/14), so 29.97p never breaks and 23.98p can: when a codec-family or quality-class
switch re-selects a record that still says 2160, the image path stays 2160 while the output record is 2560 — a 16:9
picture letterboxed inside the 3:2 frame.

This design closes the gap: **18 keys, 72 sites, 180 bytes, 54 guards**, no code.

| Group | Sites | Change |
|---|---|---|
| Descriptor | `ds+0x58` (u16) × 18 | `2160 -> 2560` |
| Profile | `pf-0x1a` (u16), `pf+0x18` (u32), `pf+0x6c` (u16) × 18 | `2160 -> 2560` |

The 18 keys: `101613 101615 101617` `101706 101707 101708` `101909 101911 101913`
`102004 102005 102006` (the variant-B twins of the 12 covered records) and `102203 102204 102205`
`102300 102301 102302` (variant A, keys the design never lists). Twins are byte-identical in the `0x100`-byte
record apart from the key id and three fields (`-0x18` u8, `+0x36` u16, `+0x3f` u8, all key-relative);
`+0xe8` is the next record's `+0x08`, not a field of the record.

## Verify

```bash
# schema, four sites per key, guard widths, totals, no double write (no binaries)
python3 contrib/fx30_2560_gapfill/verify_og2560_gapfill_fx30_601.py --selftest

# plus the camera probe: every site and guard, the record ids, +0x78 == 24,
# the kit's own words, and the 30/30 union
python3 contrib/fx30_2560_gapfill/verify_og2560_gapfill_fx30_601.py \
    --probe /path/to/fx30_57k_probe.bin
```

The probe is the 2026-11-26 5.7K probe (`SHA-256 0d2928f8…`) whose `AVWN` chunk holds `av-cam.bin` from
`0x380000`. It reproduces **101 of 101** `old` bytes of `ogfile2560_hs_s_fx30_v2`, so the two designs read the
same baseline. Output:

```text
[PASS] selftest: 18 keys, 72 sites, 180 bytes, 54 guards, all 2160 -> 2560
[PASS] probe SHA-256 0d2928f8f590e245..., av-cam.bin 0x380000..0x3e0000
[PASS] all 72 sites read 2160 in the probe
[PASS] all 18 keys hold their id, +0x78 == 24, variants 6 A / 12 B
[PASS] all 54 guards match the probe
[PASS] keys are disjoint from the kit's 12 of this set: 12 + 18 = 30/30
[PASS] all 101 kit av-cam.bin words reproduce from the same probe (same baseline)
[PASS] no site overlaps the kit's 101 words: both can be applied in any order
```

## Composition

- Apply with `ogfile2560_hs_s_fx30_v2` (or `_v1`), `ogsq_fx30_v2` and `outsz2560_fx30_v1`. The key sets are
  disjoint and no address is written twice, so the two encoder designs compose in either order.
- This design touches `av-cam.bin` only; `libmpr.so` (S-I, MP4 metadata) and the coprocessor designs are untouched.
- Nothing is written to flash; the words live in RAM and a battery pull returns stock, as with the rest of the kit.

## Not checked

- on a camera as this standalone design on top of kit v2 (see the status line above);
- that every one of the 18 keys is reachable from the menu — the point is that a re-selected record cannot come
  back at 2160, so unreachable ones are inert;
- PAL 25p on this design: 23.98p and 29.97p were the modes run, and 25p shares the same table set and the same offsets.
