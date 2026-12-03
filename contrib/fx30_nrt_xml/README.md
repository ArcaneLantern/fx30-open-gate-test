# FX30 (`6.01`) NRT XML (`*M01.XML` + MP4 `meta -> xml `) 3:2 (`3840×2560`) Fix

This directory contains offline RAM-only `libmpr.so` patch designs and a read-only static + AArch64 Unicorn verification suite addressing issue `#28` (`60/60` `*M01.XML` sidecar files on FX30 `6.01` writing `3840×2160 / 16:9` even when the MP4 container is `3840×2560`).

No existing kit files, helper scripts, or pinned `.so` binaries are modified.

---

## 1. Firmware Baseline Verified Offline

| Artifact | SHA-256 | Notes |
|---|---|---|
| `BODYDATA.DAT` (FX30 `6.01`) | `33f287f322990b20796cafcd968d130fac04228f5b620b823f407b09a02428f9` | `version.txt`: `31182_15.2025122501`, model `0x11030082` |
| `/usr/lib/libmpr.so` | `2ba4e927c2f9eef19802c46adbce8de3902536af300a9827b22356658924e9ce` | `PT_LOAD[0]` `0x0..0x2e195c`; matches `ogfile2560_hs_s_fx30_v2` |
| `av-cam.bin` | `35a17d2db0131a1c2a83f29a11722b69924ea70eae801ff69d343cecddded8a3` | Matches `ogfile2560_hs_s_fx30_v2` / `avdec8k_fx30_v1` |
| `cpapp-b.bin` | `2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247` | Matches `ogsq_fx30_v2` |

---

## 2. Root Cause & Dual-Output Trace (`0x2d4248` Lead)

- **`0x2d4248`** is the `.rodata` string literal `"NonRealTimeMeta"` referenced by the static XML tag-table constructor (`0x8d33c..0x8d344`, alongside `"VideoLayout"` `0x2d4388`, `"pixel"` `0x2d45b1`, `"numOfVerticalLine"` `0x2d45b7`, `"aspectRatio"` `0x2cfcee`, and the 5-entry aspect enum table at `0x8fe4c..0x8febc`: `0="4:3"`, `1="16:9"`, `2="256:135"`, `3="512:389"`, `4="mixed"` — no `"3:2"` entry exists).
- **One serialized XML buffer feeds both outputs:**
  1. `XavcsMovieWriter` (`0x11d928 -> 0x115fec`) fills the NRT descriptor (`0x1164a8..0x1164bc` sets `3840×2160`; `0x116234..0x116248` sets `aspectRatio=1` for 16:9 modes, `2` for DCI 4K `4096×2160`).
  2. `XavcsMovieWriter` (`0x11d9d8`) calls **`NrtMetaWrapper::Init` (`0x2500fc`)**:
     - `0x250214 -> 0x24d7c8` looks up the `videoCodec` enum from `(width, height, ...)` before `SetVideoFrame` (`0x250264`). Patching `0x1164b0` (`2160 -> 2560`) upstream breaks `0x24d7c8` (returns `0x97`), causing `NrtMetaWrapper::Init` to abort at `0x250284` before `SetVideoLayout` (`0x2502d0`) and `SetDevice` (`0x2503ec`) — stripping `<Device>` and breaking Gyroflow gyro detection.
     - Right after `SetVideoFrame` succeeds, `0x250288..0x2502d0` populates `VideoLayout` and calls `SetVideoLayout` (`0x238260 -> 0x240694 -> 0x2378a4 -> 0x2311ec`). Inside `SetVideoLayout` (`0x2311ec`), `pixel` and `numOfVerticalLine` are formatted directly as unsigned decimals with no resolution whitelist, and clearing `b_aspectValid` (`[x22, #8] = 0`) skips writing `aspectRatio="..."` (`0x2313fc: cbz w0, #0x231440`).
  3. On recording stop, `XavcsMovieWriter` (`0x120234..0x120248`) calls `NrtMetaWrapper::0x2507f0` **once** to serialize XML into the shared 2 MB buffer `[XavcsMovieWriter+0x908]` (`== [RecMngInfo+0x20]` from `SetMainReadyParam` `0xcaa18`):
     - **Embedded MP4 `meta -> xml ` box (`'nrtm'`):** `0x1202f8 -> 0x1169fc -> 0x118118 -> 0x11821c (bl 0x220518)`.
     - **External `CLIP/CxxxxM01.XML` sidecar:** `0x1206b8 (EvtStopCmp xml_size) -> 0xda4d0 (RecvWriterEvtStopCmp [RecMngInfo+0x28]) -> 0xd2a80..0xd2aa4 (EnqueueFileQueueStopCmp) -> 0xd3e9c..0xd3ec0 (FileQueueStopCmp Fsys_Open/Fsys_Write/Fsys_Close of [RecMngInfo+0x490] ./CLIP/CxxxxM01.XML)`.
- `M4ROOT/MEDIAPRO.XML` is generated separately by `SetMediaProfileClipInfoParam` (`0xd5224`) / `TransAspectRatio2String` (`0x185650`) and is not `*M01.XML`.

---

## 3. Two RAM-Only Design Options

1. **`mp4_3x2_fx30_601.json` (8-site cross-body parity with ZV-E1 `2.02` / a7S III `5.01` / FX3 `7.02`, exact `+0x2c` shift from FX3 `7.02`):**
   - `L2-mp4-avc` (`0x21ff68`), `L2-mp4-hevc` (`0x2200a0`): `mov w6, #0x870 -> #0xa00` (already in `ogfile2560_hs_s_fx30_v2`)
   - `L2-lvl-avc` (`0x21fb38`), `L2-lvl-hevc` (`0x21fc94`): `b.eq -> b.hs` (keeps Level 5.x for both `2160` and `2560`)
   - `L3-nrt-vline` (`0x2502a8`): `ldrh w0, [x20, #0x5e]` (`80be4079`) -> `mov w0, #0xa00` (`00408152`)
   - `L3-nrt-noasp` (`0x2502b4`): `mov w0, #1` (`20008052`) -> `mov w0, #0` (`00008052`)
   - `L4-play-w` (`0x22235c`), `L4-play-h` (`0x222360`): repurposes unused 8K `7680×4320` slot to `3840×2560` while keeping `3840×2160` and `1920×1080` playback intact.
   - *Caveat:* Because `0x2502a8`/`0x2502b4` are unconditional, recording `1920×1080` HD, `1280×720` proxy, or `4096×2160` DCI 4K clips while applied also writes `numOfVerticalLine="2560"` without `aspectRatio` until putback/battery pull.

2. **`nrt_xml_fx30_601_guarded.json` (standalone XML-only add-on, 14 modified instructions at `0x250290..0x2502c8`, zero code cave, zero branches, zero overlap with `ogfile2560_hs_s_fx30_v2`):**
   - Evaluates `height == 2160 && aspectRatio == 1` in-place via `cmp w0, #0x870; ccmp w7, #1, #0, eq; cset w5, ne; csel w0, w6, w0, eq`:
     - `3840×2160` (`aspectRatio=1` -> open-gate `3840×2560`): writes `pixel="3840" numOfVerticalLine="2560"`, omits `aspectRatio`.
     - `4096×2160` (`aspectRatio=2`, DCI 4K): preserves `pixel="4096" numOfVerticalLine="2160" aspectRatio="256:135"`.
     - `1920×1080` (XAVC S HD) & `1280×720` (Proxy): preserve `1080`/`720` and `aspectRatio="16:9"`.

---

## 4. Verification Status & Commands

- **Emulated & verified offline:** Static SHA-256, ELF `PT_LOAD[0]` check, `.rodata` `0x2d4248` check, non-overlapping guards, Capstone AArch64 decode, 100% bit-for-bit putback restoration, and Unicorn AArch64 emulation of unmodified FX30 `6.01` `NrtMetaWrapper::Init` (`0x2500fc`), `SetVideoLayout` (`0x2311ec`), `CodecLevelCalc` (`0x21fafc`), and `PlaybackValidator` (`0x222268`).
- **Not yet run on a physical FX30 `6.01` camera:** Strictly volatile RAM-only (`persistent_writes: false`); physical camera confirmation of generated `*M01.XML` and MP4 `meta -> xml ` atoms is still pending.

```bash
python3 -B contrib/fx30_nrt_xml/verify_fx30_nrt_xml.py --selftest
python3 -B contrib/fx30_nrt_xml/verify_fx30_nrt_xml.py --all --libmpr /path/to/fx30_601/libmpr.so
```
