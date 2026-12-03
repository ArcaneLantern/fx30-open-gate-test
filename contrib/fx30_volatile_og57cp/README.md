# FX30 6.01 — Volatile Movie-Only `HsTypeToIndex` & Drop-In Volatile `og57cp`

Offline-designed and Unicorn-verified 100% volatile coprocessor `.text` RAM patch (`cpapp-b.bin`) that returns `idx = 4` (4 scaler units for 5.7K) in Movie 4K (`r0 == 1`, `r5 in {2, 3}`), while keeping **Still AND S&Q HD 240 fps (`r0 != 1`) 100% stock** with **ZERO writes to `0x0155d630` (`CamShadow` NVRAM `BKID 0x00030072`)**.

> **Status:** Offline-verified via Capstone + Unicorn (ARM32 Thumb-2 + AArch64 `.so`). **Not yet run on physical FX30 hardware.** Cold boot / battery pull restores stock `.text` and RAM tables.

## Why not write `0x0155d630`?

In `cpapp-b.bin`, `0x0155d630` (`0x0155d620 + 0x10`) is non-volatile `CamShadow` backup memory (`BKID 0x00030072`). Legacy `og57cp_fx30_v1` wrote `0x03000000` to `0x0155d630`, which:
1. Persists across battery pulls and crashes.
2. Unconditionally overrides `r1 = 4` at `0x0046be1a..0x0046be34` in `HsTypeToIndex` (`0x0046bdd4..0x0046be8a`), including when `r0 != 1` (Still AND S&Q HD 240 fps modes `0x0aa0/0x0ae0/0x0b20/0x0bc0`), hitting `0x0046be56` (`FATAL! GetInfo.cpp:0x48c`).

## Patch (`0x0046be1a..0x0046be2a`)

Unlike ZV-E10 II, FX30's `r5 in {2, 3}` path at `0x0046be04..0x0046be0c` has no `r0 == 0` guard. Instead, the 16 bytes at `0x0046be1a..0x0046be2a` replace the `0x0155d630` CamShadow read directly:

```text
0x0046be1a: 0128       cmp   r0, #1          ; Movie (1) vs Still / S&Q HD 240fps (0)
0x0046be1c: 0ad1       bne   #0x46be34       ; r0 != 1 -> leave stock r1 untouched
0x0046be1e: aa1e       subs  r2, r5, #2
0x0046be20: 012a       cmp   r2, #1          ; r5 in {2, 3} (Movie 4K)?
0x0046be22: 98bf       it    ls
0x0046be24: 0421       movls r1, #4          ; Movie 4K -> 4 scaler units (idx = 4)
0x0046be26: 00f005b8   b.w   #0x46be34       ; jump over dead CamShadow lookup
```

- **Movie 4K (`r0 == 1`, `r5 in {2, 3}`):** `r1 = 4` -> returns `idx = 4` (4 scaler units for 5.7K).
- **Movie HD (`r0 == 1`, `r5 not in {1, 2, 3}`):** keeps stock `r1` -> returns stock `idx = 3`.
- **Still & S&Q HD 240 fps (`r0 != 1`):** branches straight to `0x0046be34` -> 100% stock (`idx = 0`/`1`), never hits `0x0046be56` FATAL.
- **NVRAM (`0x0155d630`):** zero writes; guarded to verify `0x0155d630 == 0x00000000` before applying.

## Files

| File | Purpose |
|---|---|
| `volatile_hstype_fx30_601.json` | Standalone `.text` patch JSON (4 sites / 16B at `0x0046be1a..0x0046be2a`, 4x 16B code anchors, `0x0155d630 == 0` guard) |
| `og57cp_volatile_fx30_v1.json` | Drop-in volatile replacement for `og57cp_fx30_v1` omitting `0x0155d630` (4 `.text` + 4 RAM table sites, zero `0x0155d630` writes) |
| `expected_sites_vol_hstype_fx30.h` | C header matching both JSONs |
| `src/fx30_vol_hstype.c` | Freestanding AArch64 helper (`LEVEL=41/42` standalone `.text`; `LEVEL=43/44` drop-in `og57cp_volatile`; 4 KiB code page verify + rollback, 64B-line RAM RMW + rollback, `readcheck_result.txt` contract) |
| `build.sh` | Reproducible Zig 0.13.0 (`clang 18.1.6`) AArch64 `.so` builder |
| `libJit_fx30_vol_hstype_apply.so` | Standalone `.text` apply helper (9,008 B) |
| `libJit_fx30_vol_hstype_putback.so` | Standalone `.text` putback helper (9,008 B) |
| `libJit_fx30_og57cp_vol_apply.so` | Drop-in volatile `og57cp` apply helper (11,568 B) |
| `libJit_fx30_og57cp_vol_putback.so` | Drop-in volatile `og57cp` putback helper (11,568 B) |
| `verify_volatile_hstype.py` | Offline Capstone + Unicorn ARM32 (Movie/Still/S&Q 240fps) + ARM64 + 2-build reproducibility verifier |
| `SHA256SUMS` | SHA-256 manifest for all committed artifacts |

## Offline Verification

```bash
"/Users/jeromykovatana/Camera Upgrades/sony-opengate-studio/.venv/bin/python" verify_volatile_hstype.py
shasum -a 256 -c SHA256SUMS
```
