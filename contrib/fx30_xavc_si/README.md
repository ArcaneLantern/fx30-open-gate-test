# FX30 6.01 XAVC S-I 4K All-Intra 3840x2560 Add-on (`og_xavcsi_fx30_601`)

> **Status: Offline-verified only (Unicorn ARM64 emulation + static ELF/DMM analysis). Not yet tested on physical ILME-FX30 hardware.**

Volatile RAM add-on enabling **XAVC S-I 4K (All-Intra 3840x2560 at 23.98p, 25p, and 29.97p)** on **Sony ILME-FX30 firmware `6.01`** (`version.txt`: `31182_15.2025122501`), layered on top of `ogsq_fx30_v2 + outsz2560_fx30_v1 + ogfile2560_hs_s_fx30_v2` with zero site or guard overlap.

## Firmware Baseline (`fx30_601`)

| Artifact | SHA-256 | Notes |
| --- | --- | --- |
| `av-cam.bin` | `35a17d2db0131a1c2a83f29a11722b69924ea70eae801ff69d343cecddded8a3` | Size `0xcb85d0` (`13,338,064` B) |
| `libmpr.so` | `2ba4e927c2f9eef19802c46adbce8de3902536af300a9827b22356658924e9ce` | `PT_LOAD[0]` `filesz=memsz=3021148` (`0x2e195c`) |
| `DmmCfg.bin` | `7f89a964a49ce58eafea7059b2e70bf5864987fa58f526a7849db47789d2d9dc` | Checked only; **no DmmCfg patches applied** |
| `cpapp-b.bin` | `2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247` | Reference baseline |

## Root-Cause Findings (Disassembly + Unicorn Emulation)

### 1. Why stock-level `3840x2560` AVC stalls/rejects: `profile + 0xa7` (`0x33` -> `0x3c`, Level 5.1 -> 6.0)
- `3840x2560` is `240 x 160 = 38,400` macroblocks, which exceeds the H.264 Level 5.1 and 5.2 ceiling (`MaxFS = 36,864` macroblocks). Level **6.0** (`level_idc = 60 = 0x3c`, `MaxFS = 139,264` macroblocks) is the lowest compliant AVC level (matching Sony's own stock high-FS AVC `102700..102705` profiles).
- In `av-cam.bin`, `profile + 0xa7` is directly read at two sites:
  - `0x220a80` in `start_block` (`0x220208`, AVC path): `ldrb w9, [x10, #0xa7]` stored into `seq_block + 0x24` (`strb w9, [x22, #0x24]`), logged as `[ENCHANDLER]Profile:%d Level:%d` (`0x21e4a8`) and sent to `vcd_firmware_imola2.bin`.
  - `0x224740` in `LEVEL_GET` (`0x224700`): `ldrb w8, [x8, #0xa7]`.
  - *(Note: `0x220940` in `start_block` reads `[x9, #0xa7]` on the non-AVC branch; the AVC branch is `0x220a80`.)*
- In `libmpr.so`, `CodecLevelCalc` (`0x21fafc`, AVC branch at `0x21fc00`) derives MP4 `avcC` `AVCLevelIndication` (`0x33`/`0x34`) from bitrate, independent of frame height.

### 2. `profile + 0x90` (`2160 -> 2560`, `0x0870 -> 0x0a00`)
- Static third `(w, h)` pair at `+0x8e/+0x90` inside the `0x100`-byte AVC profile struct (symmetric to HEVC `+0x8a/+0x8c`).
- Unicorn `UC_HOOK_MEM_READ` tracing across `PROF_SEL` (`0x22477c`), `BUILDER` (`0x220208`), `LEVEL_GET` (`0x224700`), and `RATE_CTRL` (`0x224154`) proves `av-cam.bin` never reads `+0x04/+0x06`, `+0x34/+0x38`, or `+0x8e/+0x90` at runtime.
- Patched to `2560` in `og_xavcsi_fx30_601.json` for structural parity with `og_xavcsi_fx3_702.json`.

### 3. `libmpr.so` `mpr::pconv::m_vpcSt[9]` (`0x2e0cb2`, `2160 -> 2560`)
- `_ZN3mpr5pconv7m_vpcStE` lives at `0x2e0bb0` (`0x1c` stride, 13 rows `0..12`, row 9 at `0x2e0cac`, `u16` height at `0x2e0cb2`).
- Tracing `.rela.dyn` `0x06ca40` -> `GOT[0x2f9d90]` shows **only two readers** in `libmpr.so` (`0x118d48` and `0x11d588`) and zero elsewhere. Both load `m_vpcSt[comb].intra` (`+0x18`) first (`ldr w3, [x3, #0x18]; cbnz w3, ...`) and immediately branch away when `intra == 1` (row 9) without reading `+0x04/+0x06` (`0x2e0cb0`/`0x2e0cb2`).
- Confirmed dead at runtime by Unicorn emulation and **omitted** from patches.

### 4. `DmmCfg.bin` key `0x57f` (`id 0x43e`, `flg=0x10f`)
- Stock `DmmCfg.bin` provisions 4 units of `0x57f` at `24,676,096` B (`0x01788700` = `23.53 MiB`) each:
  - **3 units** in `Group @0x07cd8` (`gid=0x88`, parent `0x6fa` = `74,448,896` B / `71.00 MiB`, total `74,028,288` B -> `420,608` B headroom).
  - **1 unit** in `Group @0x07f30` (`gid=0x8c`, parent `0x74d` = `81,788,928` B / `78.00 MiB`, total `78,589,696` B -> `3,199,232` B headroom).
- The `ogsq_fx30_v2` first-stage raster (`3008 + 3008 = 6016` bytes/row x `3976` rows = `23,919,616` B = `22.81 MiB`) **already fits** inside stock `0x57f` with `756,480` B to spare.
- Raising `0x57f` to `28.50 MiB` (`29,884,416` B) overflows both parent pools (`85.50 MiB > 71.00 MiB` and `79.92 MiB > 78.00 MiB`) if all three `0x57f` units keep `0x57f` without also adjusting `0x6fa`/`0x74d` or reassigning unit 3 (e.g., to `0x8fe` at `1.00 MiB` -> `58.0 MiB <= 71.00 MiB`). Because `ogsq_fx30_v2` fits in `22.81 MiB <= 23.53 MiB`, `DmmCfg` **must remain stock** (`0` patches) for this kit.

### 5. `Opt-vprf-si` (`libmpr.so` `0x220f8c`) Caveat & No-`ogfile` Trace
- `0x220f8c` inside `FUN_00220eb4` is patched from `mov w1, #0xf790` (`01f29e52`) to `mov w1, #0xf600` (`01c09e52`), adjusting the `(w << 16) | h` constant so `(3840 << 16) | 2560` yields `0` and selects the 4K XAVC S-I VPRF UUID (`060e2b340401010a0401020201323001`) instead of falling back to HD (`...0201`).
- **Why standalone direct-descriptor designs don't need `0x220f8c` vs why `ogfile2560_hs_s_fx30_v2` does:**
  - `libmpr.so` `config()` (`0x21fef0`) fills `cfg+0x28` from its compiled-in switch table (`0x21ff68: mov w6, #0x870` = `2160` for `comb=9`), not from `av-cam.bin` descriptors.
  - With **only** the 6 descriptor patches (and no `ogfile` `0x21ff68` patch), `config(9)` still writes `(3840 << 16) | 2160`, so `FUN_00220eb4` is reached (`0x22115c`) and **stock** `#0xf790` emits the 4K UUID `060e2b340401010a0401020201323001` (confirmed in Unicorn).
  - Once `ogfile2560_hs_s_fx30_v2` patches `0x21ff68` to `2560` (`#0xa00`), `config(9)` passes `(3840 << 16) | 2560` into `FUN_00220eb4`; without `Opt-vprf-si`, stock `#0xf790` misses and emits the HD fallback UUID (`060e2b340401010a0401020201323103` / `...04`). Adding `Opt-vprf-si` restores the 4K UUID.
- **Caveat**: because the 4K check uses a single constant subtraction, shifting `2160 -> 2560` causes stock `3840x2160` and DCI `4096x2160` S-I requests (tested as negative controls in the verifier) to fall back to the HD UUID while `ogfile` Open Gate is active; cold reboot restores stock.

### 6. Twins `205204..205209` (`desc[164..169]`) Reachability Proof
- Scanning `av-cam.bin` shows only 3 `ADRP+ADD` references to the descriptor table `0x392758`: `0x2245b4` (`MATCH` at `0x224490`), `0x21d3ec` (reads `[desc+0x28]` using `MATCH`'s returned index), and `0x224470` (reads `[desc+0x3c]` using `MATCH`'s returned index).
- `MATCH` scans linearly from `x0 = 3` (`0x2245cc`) and returns on the first matching row (`0x2246c4: b #0x2246e0`), comparing `+0x00..+0x18`, `+0x24`, `+0x40..+0x58`, `+0x7e`, `+0x80`.
- Each `desc[112..117]` (`105204..105209`) and its `desc[164..169]` twin (`205204..205209`) are byte-identical across every `MATCH`-tested field (differing only at `+0x28` key, `+0x38` `use_core`, `+0x3c`, and `+0x78`). Because `112..117 < 164..169`, `MATCH` always selects `105204..105209` first for `3840x2560` regardless of rate or quality class.

## Patch Summary (`og_xavcsi_fx30_601.json`)

- **38 patches, 84 bytes total, 23 x 16-byte context/key guards**:
  - `libmpr.so` (2 sites, 6 B, all inside `PT_LOAD[0]`):
    - `0x2cb216` (`2` B): `g_videoParamComb[9].height` `2160 -> 2560` (`7008 -> 000a`)
    - `0x220f8c` (`4` B): `Opt-vprf-si` `mov w1, #0xf790 -> mov w1, #0xf600` (`01f29e52 -> 01c09e52`)
  - `av-cam.bin` (36 sites, 78 B across 6 Intra descriptors `112..117` / keys `105204..105209` for `29.97p`, `25p`, `23.98p` in both quality-class groups):
    - Descriptors `112..117` (`0x3966d8..0x3969a8`, `+0x80`): `7008 -> 000a` (`2160 -> 2560`)
    - Profiles `105204..105209` (`0x3b19e8..0x3b1ee8`):
      - `+0x06`: `7008 -> 000a` (`2160 -> 2560`)
      - `+0x38`: `70080000 -> 000a0000` (`2160 -> 2560`)
      - `+0x56`: `3004 -> 0005` (`1072 -> 1280` core-1 MB rows, read by `start_block` at `0x22061c`)
      - `+0x90`: `7008 -> 000a` (`2160 -> 2560`)
      - `+0xa7`: `33 -> 3c` (AVC Level `5.1 -> 6.0`, read at `0x220a80` and `0x224740`)
- **Excluded S-I modes** (explicitly checked untouched across all 392 non-patched S-I/4K descriptors): `50p` (`105201`), `59.94p` (`105200`), S&Q (`105218`/`105219`), and `205204..205209` twins (`desc[164..169]`).
- **Cross-design non-overlap**: verified `0` byte overlaps against 227 spans across `ogfile2560_hs_s_fx30_v2`, `ogfile2560_hs_s_fx30_v1`, `avdec8k_fx30_v1`, `nrt_xml_fx30_601_guarded`, and `mp4_3x2_fx30_601`.

## Verification

```bash
# Schema, 16-byte guards, Capstone ARM64 disassembly, and 227-span non-overlap check (no binaries required):
python3 contrib/fx30_xavc_si/verify_fx30_xavc_si.py --selftest

# Full offline verification + Unicorn ARM64 emulation (av-cam.bin, libmpr.so, DmmCfg.bin, cpapp-b.bin):
python3 contrib/fx30_xavc_si/verify_fx30_xavc_si.py --all \
  --avcam  /path/to/fx30_601/av-cam.bin \
  --libmpr /path/to/fx30_601/libmpr.so \
  --dmmcfg /path/to/fx30_601/DmmCfg.bin \
  --cpapp  /path/to/fx30_601/cpapp-b.bin
```

Latest verified output (`sony-opengate-studio/.venv/bin/python` with `unicorn` + `capstone`):

```text
[PASS] selftest: 38 patches, 23 16B guards, 227 cross-design spans (0 overlaps)
[PASS] SHA-256, ELF64 PT_LOAD[0], 23x 16B guards, and 100% bit-for-bit apply/putback verified
[PASS] FX30 av-cam.bin function fingerprints & instruction sites verified
[PASS] Unicorn av-cam.bin: 6 S-I descriptors/profiles, 392 untouched S-I rows, UNITFN(->type 4), BUILDER(1280/lvl 60), +0x90 unread
[PASS] Unicorn libmpr.so: comb[9]=3840x2560, 16 MP4 requests + VPRF UUID verified, m_vpcSt[9] deadness proved
[PASS] DmmCfg.bin: key 0x57f (id 0x43e, 23.53 MiB) holds 6016x3976; 28.50 MiB overflows 0x6fa (71 MiB) & 0x74d (78 MiB)
```
