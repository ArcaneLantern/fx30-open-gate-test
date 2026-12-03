# FX30 6.01: HDMI shows the open gate 3:2 picture (`hdmi32_fx30_601`)

> **Status: the six sites ran on an ILME-FX30 (6.01) inside the `fx30_cp_30p_v7` helper of
> [gudelgado1/fx30-opengate-4k-pro](https://github.com/gudelgado1/fx30-opengate-4k-pro), with an Atomos on HDMI.
> They have not been applied as this standalone design on top of kit v2 yet.**

Kit v2 says, in `README.md` line 178: *"HDMI output is not part of this kit and has not been checked."* The rear
screen gets its 3:2 layout through `lcd32dsq_fx30_v1`; the display path that feeds HDMI does not, so an external
monitor shows the 16:9 live view (the squeezed 3:2 picture) and the focus/tracking frames are dropped on it.

This design adds the missing half: **6 sites, 58 bytes, 9 guards, four groups**.

| Group | Sites | What it does |
|---|---|---|
| Clean HDMI (`HDMI Info. Display = Off`) | `0x1e2cec` (4 B), `0x1e2d40` (4 B) | `bne -> b` lets `(HDMI 16:9, Movie)` consult the fit table, then `fill (0) -> pillarbox (2)` gives the whole 3:2 picture: **1620 x 1080** in 1080p, **3240 x 2160** in 4K |
| Cinema OSD (`HDMI Info. Display = On`) | `0x1e322a` (44 B) | Thumb-2 cave in the VDF Cinema path, fires only when the output is HDMI and the OSD sub-rect is `480 x 360`; computes `out.w = (out.h * 3) >> 1` and `out.x = (disp_W - out.w) >> 1`: **1216 x 810** in 1080p, **2428 x 1620** in 4K, inside the status bars |
| AF on HDMI | `0x1284e6`, `0x128c9c`, `0x129462` (2 B each) | bypass the 4:3 LCD `+/-5 px` rect guard (`beq -> beq` to the `return 1`), so `cpActAfWindow`, `cpActAfWindowRemoteSend` and `cpActTrackingFrame` draw on HDMI |
| — | — | LCD, EVF, stills, menus, Fn and playback keep the stock path |

The AF frames line up in every mode because `0x128708` maps the sensor AF coordinates through the live display
rect (`0x005dd42e`): `Spot`, `Center Fix`, `Expand Spot`, `Zone`, `Wide` and Real-time Tracking follow Clean HDMI
and Cinema OSD without per-mode tables.

## Why stock does not do it

`0x1e2ce8` is the fit-mode function. Its `(HDMI 16:9, Movie)` branch is a `bne` that skips the fit table, and the
table entry the branch would read is `fill`; the Cinema path at `0x1e3114` hard-codes a 16:9 sub-rect. Patching the
ratio function alone (what `lcd32dsq_fx30_v1` does for the rear panel) is not enough: the HDMI branch never reads it.

## Composition

- **Goes with** `lcd32dsq_fx30_v1` (it already sets the `2/3` picture ratio the fit table reads), plus the sensor and
  encoder steps. The four groups are independent of the sensor window and of the descriptor work.
- **No site overlaps** any of the 76 words of the other coprocessor designs. There is one ordering detail: the
  `0x1e2ce8` guard of `lcd32dsq_fx30_v1` is a 16-byte window that includes `0x1e2cec`, so apply that design first, and
  do not re-check that guard after this one. The verifier prints this as a `[WARN]`.
- Removing the battery for ten seconds returns stock, as with every other RAM step.

## Verify

```bash
# schema, lengths, totals, measured rects (no binaries)
python3 contrib/fx30_hdmi_3x2/verify_hdmi32_fx30_601.py --selftest

# plus the stock image: SHA-256, every site's old bytes, every guard, overlap with the sibling designs
python3 contrib/fx30_hdmi_3x2/verify_hdmi32_fx30_601.py --cpapp /path/to/fx30_601/cpapp-b.bin
```

The image is `cpapp-b.bin` 6.01, SHA-256 `2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247`
(the same baseline as `lcd32dsq_fx30_v1`); a RAM address maps to the file at `address - 0x108000`.

## Not checked

- on the camera as this standalone design on top of kit v2 (see the status line above);
- with a capture card: the rects were read from the camera's monitor output and from the Atomos, not from a grabber;
- on PAL 25p: the VDF paths do not depend on the frame rate, but only 23.98p and 29.97p were run.
