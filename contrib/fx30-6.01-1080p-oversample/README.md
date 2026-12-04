# FX30 6.01 — 1080p oversampling (L41 / L42)

This is a standalone **ILME-FX30 firmware 6.01** contribution, not an open-gate step. Four Thumb-2 `MOV.W` instructions make the 1080p 59.94p (NTSC) / 50p (PAL) paths request drive mode `0x0820` (the stock 4K60 6K 1:1 readout, Col 1) instead of `0x0B20` (3×3 skipping, Col 4). The camera still encodes 1920×1080. Only four instruction sites change: 16 instruction bytes checked and supplied, four byte values actually changed, two 4 KiB CP RAM pages transferred. No P2S/LUT, sensor register, stored record, scaler, encoder or screen patch is included.

## Files

| File | Bytes | SHA-256 | Purpose |
|---|---:|---|---|
| `libJit_fx30_L41.so` | 8920 | `3adae521e5e875d881496f76db3e49111094a14558e45517935a22dd8576a4ac` | Apply A1–A4 |
| `libJit_fx30_L42.so` | 8920 | `4aeaab4ca0499a66df96799d9f2fbcf42c3c368e50f881eb0f9403c12a4b3651` | Put back A1–A4 |
| `expected_sites_1080pos_fx30_v1.h` | 994 | `4ab500dca691e62ad9d87e079c53ea12d5fa62feb2b682752f542b982773bb3d` | Site and page table |
| `fx30_run.steps.diff` | 2462 | `c605ac690736861aad59a6c699ea50d73d18245834ffa2dcadeae55f6ad0598b` | Two hunks: the two local pins (with the standalone note) and the `--writes-memory` help |
| `src/fx30_1080pos.c` | 8910 | `13dd4b3d5ba5ee22b29bd0b75de5f2c1b8d51e5f2ea5f4fc2847abfcc2c56a3e` | Corresponding helper source |
| `build.sh` | 1540 | `404cf91958ddf7b717cea065fc651fc506e25c3e5d6c6e9d526c901c39be9374` | Rebuild both helpers and the link-only stub |

`SHA256SUMS` also covers this README. These are contributor pins, **not PIN-verified by the kit author**.

### Build offline

```sh
# In this contribution folder; rebuild/ must not yet exist.
sh build.sh rebuild
cmp libJit_fx30_L41.so rebuild/libJit_fx30_L41.so
cmp libJit_fx30_L42.so rebuild/libJit_fx30_L42.so
sha256sum -c SHA256SUMS
```

Uses Zig 0.17.1 (`ZIG=/path/to/zig` optional). The verified macOS/arm64 compiler executable SHA-256 is `59fc9a6973d151a65a7f523ac25abdb93ac9dd5088975c782098d0dd91fe7f9b`. Two isolated builds produced identical bytes for both helpers. Output is freestanding ELF64 AArch64 DYN, `SONAME libJit.so`, one `.init_array` constructor, no libc, `NEEDED libsencore.so` only. The build creates a link-only `libsencore.so` stub inside `rebuild/intermediates`; **do not copy that stub to the kit or camera**. The stock service supplies the actual library. No dump, extracted firmware, or local project paths are needed to rebuild.

## Apply / put back (manual; not run with this kit)

**Step numbering:** 41/42 were chosen because the kit already uses 21/22 for read-only raw ports and VCD codec checks. The result header uses the number of the step.

Only start from a **cold boot with clean stock CP RAM** (battery out for about 10 seconds), with the stock sensor window and no other write steps. In a checkout of `ArcaneLantern/fx30-open-gate-test` at `73d1b8d73da05781dfcba799143760b588ae4f1e`, the diff applies from repo root. Install the two `.so` files in **`windows/tools/camera_tests/CT6_memory_read_check/helper_fx30/`**, where `fx30_run.py` looks for them. Run `fx30_run.py` directly from `CT6_memory_read_check` in the kit's configured Python environment. `fx30_apply.py` has hardcoded sequences; it is unchanged and does not support these steps.

```text
python fx30_run.py L41 --go --writes-memory --firmware-shown 6.01
python fx30_run.py L42 --go --writes-memory --firmware-shown 6.01
```

For putback without rebooting, the kit normally recognizes the last saved result. If it refuses because a result already exists, its documented `--clear-result SHA256` accepts only the matching hash of a saved result. Otherwise a battery pull restores stock CP RAM. Do not put back over an unknown or partially changed set; cold-boot instead.

**Manual flash-staging consent is required before using any loader.** The pinned upstream runner has `--go` and `--writes-memory`, **not** `--allow-flash-staging` (that flag belongs to the separate Stage 1 loader). Do not pass undocumented flags or bypass any loader-specific consent. The kit temporarily stages `/tmp/jiritsu/libJit.so` on `/dev/nflasha6` (VFAT, service flash), then removes it. That is a flash write, distinct from firmware partition writes. The payload changes volatile CP RAM only and reports to `/tmp_wbshd` (tmpfs); a cold boot does not remove a library left behind by an interrupted staging session. Follow the kit's cleanup guidance in that case.

The constructor creates `/tmp_wbshd/readcheck_result.txt` with `O_EXCL`, and does nothing if the file already exists. It checks **all 16 bytes before writing either page**: all stock or all target are the only accepted states. Mixed/unexpected bytes produce `NOT DONE` and zero CP writes. If already in the requested state it emits `NOTHING TO DO`. For a write it preserves every non-site byte in the page image and checks all 4096 bytes after DMA. On a transfer or verification failure it attempts to restore every touched page to its entry image and verifies the restoration. `!! UNDO INCOMPLETE` means cold-boot before use. This is best-effort rollback, not an atomic two-page write. Treat missing or incomplete output as failure, not as proof that no write occurred.

## Measured on FX30 6.01 (Stage 1, NTSC only)

These six clips were recorded by Gustavo using the separate Stage 1 helper, **not** these L41/L42 binaries or the upstream runner. C1405 and C1406 were captured with Stage 1 loaded; their mode sites were unchanged. The C1405 image comparison is against 4K downscaled to 1080p with Lanczos. Centre sharpness is `lap_std`, fine-detail ROI is `lap_rms`, and temporal MAD is `avg_mad` from the Stage 1 analysis.

| Clip | Mode | Recorded pixels | fps (exact) | Frames | PTS anomalies | Duplicate pairs | Temporal MAD | Centre | Fine ROI |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| C1403 | HD60 patched | 1920×1080 | 60000/1001 | 330 | 0 | 0 | 0.497 | 4.523 | 9.286 |
| C1404 | HD60 patched | 1920×1080 | 60000/1001 | 360 | 0 | 0 | 0.555 | 4.538 | 9.226 |
| C1405 | 4K60 unchanged | 3840×2160 | 60000/1001 | 510 | 0 | 0 | 0.883 | 4.644 | 8.972 |
| C1406 | HD120 unchanged | 1920×1080 | 120000/1001 | 1260 | 0 | 0 | 0.873 | 3.744 | 5.698 |
| C1407 | HD60 stock | 1920×1080 | 60000/1001 | 360 | 0 | 0 | 0.796 | 3.431 | 5.824 |
| C1408 | HD120 stock | 1920×1080 | 120000/1001 | 600 | 0 | 0 | 0.768 | 3.712 | 5.680 |

Patched HD60 PTS intervals were `0.016683–0.016684 s`; `min_mad > 0.40`. Versus stock HD60, centre sharpness increased ~32%, fine ROI ~59% at best, and temporal MAD fell ~30–38%. The patched FOV matched the stock 4K60 readout: against C1405 downscaled to HD, template matching for C1403/C1404 found `dx/dy = (−2,+4)/(+2,+4) px`, correlation `0.8797/0.9775`. Lens compensation was ON with an EF-E adapter; native Sony E lens profiles, long takes, low-fps regressions and direct 4K60→HD60 transitions remain untested.

## Static proof and compatibility

- The local 6.01 CP dump was verified as `33816576` bytes, SHA-256 `930d49e35e2915746eeb6ce9942b147750e67f70268428dedef865d0b9ba64e4`, base `0x000C0000`, offsets `address − base`. All 16 stock bytes match. Real-VMA Thumb-2 round-trip: **263 linear disassembly entries** (109 in `LiveGetMode [0x00a7c1b8,0x00a7c2f0)`, 154 in `RecGetMode [0x0046bc00,0x0046bdd4)`; unchanged inline jump-table bytes are included), exactly two 4-byte instruction diffs per function. The 4K path (`[state,#0x3f4]` in `{2,3}`) already contains the four target `0x0820` encodings at `0x00a7c2a8/ac` and `0x0046bd78/7c`. Pages: `0x0046b000`, `0x00a7c000`; no overlaps, no P2S/LUT writes.
- **Stock sensor window only is supported.** If the kit's sensor step widens mode `0x0820` to 3968 lines, this helper would select that taller window. **Do not use 1080p59.94 with that sensor step**: estimated readout ~18.8 ms exceeds the 16.68 ms frame budget. It fits the 20.0 ms PAL 50p budget on paper; the kit's separate 6.00 PAL contribution measured a 3968-line open-gate window at 50p, **not** this combination. Treat this as an independent step; battery-pull before switching between projects. A sensor-state guard could be added in a follow-up.
- The guard checks only these four instructions. It does **not** detect other kit or third-party patches, or identify another firmware revision if those bytes happen to match. PAL 50p routing is supported by the static mode map but no PAL clip has been captured with this patch.
- Offline host mocks exercised both versions of the same C code and the pinned runner's pure write-result parser (24/24 cases); the kit's full runner, design-specific emulator, and AArch64 helpers were not executed.

## License and credits

GPL-3.0-only, matching the upstream GPL-3.0 project. The C source, site header and build script are the corresponding source for these two helpers. No firmware image or page extract is included; only the four stock/target instruction byte pairs and patch metadata. Thanks to ArcaneLantern and the contributors for the kit and 6.00 PAL packaging precedent, and Himpq/FireHydrant for the A6700 1080p readout work that inspired the Stage 1 investigation.
