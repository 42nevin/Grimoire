---
name: media-and-color-pipeline
description: "Design and audit media timebases, codec/seek state machines, A/V and external sync, display geometry, linear color, OKLCH gamut mapping and HDR/EDR rendering."
---

# Media and Color Pipeline

Ref: [Codec state machines, A/V clock recovery & color/HDR formulas](references/av-sync-codecs-and-color-spaces.md). Companions: `first-principles-axiomatic-design`, `proof-guided-implementation`, `implementation-craft`, `gpu-rendering-craft`, `apple-workflow`.

**Scope**: for an already in-gamut static UI color, use the intended theme token and verify rendered contrast in context. Stop there: no media processing, remapping or HDR changes.

## 1. Rational Clocks & Timestamp Invariants (`0` Float Seconds)

- **Exact rational time (`ticks * p / q`)**: represent every packet/frame timestamp, media range citation, and subtitle offset as `(ticks: i64, time_base: num/den)` (`AVRational`, `den > 0`). Convert between stream, codec, and audio-sample timebases strictly via 64/128-bit integer **`av_rescale_q_rnd`** (`AV_ROUND_NEAR_INF | AV_ROUND_PASS_MINMAX` so `AV_NOPTS_VALUE = INT64_MIN` passes through uncorrupted). **Never** accumulate `pts += 1.0 / fps` or store canonical positions as `f64` seconds (drifts on `30000/1001` NTSC rates and causes off-by-one frame seeks).
- **`time_base` != frame rate, `DTS` != `PTS`**: `1 / stream.time_base` is tick resolution (e.g., `1/90000` MPEG-TS, `1/1000` MKV), **not** frame rate (handle VFR frames from per-frame `PTS` deltas). Demuxed packets arrive in decode order (`DTS`); B-frame streams emit reordered presentation timestamps (`PTS` / `best_effort_timestamp`) only *after* decoding.

## 2. Decoupled Codec `send`/`receive`, EOF Drain & Seek Fencing

- **M:N `send`/`receive` loop**: `send_packet`/`receive_frame` (or `send_frame`/`receive_packet`) are async M:N queues. Call `send_*`, then **loop `receive_*` until `AVERROR(EAGAIN)` or `AVERROR_EOF`** (1 packet → `0..N` frames). On `send_*` `EAGAIN`, drain `receive_*` and **re-submit the exact packet/frame** without calling `av_packet_unref` (check C decoders on demand via `ast-grep scan --rule skills/media-and-color-pipeline/assets/sg-rules.yml <target>` ([assets/sg-rules.yml](assets/sg-rules.yml)); warning hits exit `0`—inspect stdout/JSON; if `ast-grep` is unavailable, report unavailable—never claim clean). `unref` packets/frames on every consumed/exit path.
- **EOF draining**: at stream EOF, send `NULL` **once** to enter draining mode and loop `receive_*` until `AVERROR_EOF` (plus flush delayed `swresample` / filtergraph tails via `swr_convert(..., NULL, 0)` / `av_buffersink_get_frame`)—stopping when the demuxer hits EOF drops buffered B-frames and trailing audio samples!
- **Seek is a discontinuity**: advance `seek_generation`, seek to the preceding keyframe allowing audio preroll, flush all active codecs (`avcodec_flush_buffers()`) and discard stale queues and delayed output. Tag work at submission; reject old generations even on late completion or display. Decode forward past pre-target output. **Re-anchor the new media timeline to the selected master** before resuming presentation and audio.

## 3. Clock authority, PCM layouts and display geometry

- **Choose one master**: a contracted external clock governs even with audio. Otherwise use hardware audio consumption; add `(frames written - frames still queued - additional device delay in frames) / sample rate` to the ring’s base time at normal speed. Don't double-count latency. Without an active audio clock, use monotonic time. Keep audio callbacks lock-, allocation- and syscall-free (SPSC ring). Pace video to VSync (repeat early, drop late display output); re-anchor after seeks, HDMI/Bluetooth route or sample-rate changes, speed changes (pitch-preserving time stretch, resampler delay) and sleep/wake.
- **PCM & video geometry**: handle planar (`FLTP`: `extended_data[ch]` per channel; note `data[0..7]` overflows past 8 channels!) vs. interleaved (`FLT`/`S16`) audio and explicit `AVChannelLayout` negotiation. Compute display geometry from **both** sample aspect ratio (`DAR = (coded_w_crop * sar.num) / (coded_h_crop * sar.den)`, treating `sar == 0/1` as `1/1`) **and** container display-matrix rotation/flip (`±90°/270°` transposes display aspect ratio).

## 4. Linear Premultiplied Color, `OKLCH` & HDR/EDR Headroom

- **Premultiplied linear light for compositing & scaling**: decode transfer functions (`sRGB`, `BT.709`, `PQ`, `HLG`) to **linear light** and **premultiply RGB by alpha** (`R*a, G*a, B*a, a`) before alpha blending, bilinear/Lanczos scaling, blur, or mipmapping (blending in gamma sRGB causes dark muddy fringes; interpolating straight alpha leaks RGB garbage from `alpha == 0` pixels). Guard `alpha == 0` on un-premultiply, and honor YUV color matrix (`BT.601` SD vs `BT.709` HD vs `BT.2020` UHD) **and** range (`MPEG/limited 16..235` vs `JPEG/full 0..255`).
- **`OKLCH` perceptual UI color & gamut mapping**: separate perceptual factors $(L, C, h)$ in **`OKLCH`** (`OKLab` cylindrical form) for UI themes and cross-theme contrast; carry missing hue (`none`) on achromatic endpoints (`C ~ 0`) to prevent spurious rainbow hue sweeps, and gamut-map high-chroma colors to target `Display P3` / `sRGB` by **reducing chroma $C$ via binary search** ($\Delta E_{OK} < 0.02$, preserving $L$ and hue $h$) rather than per-channel RGB clamping (which skews hue).
- **HDR (`PQ` / `HLG`) & dynamic EDR headroom**: decode `SMPTE ST 2084 (PQ)` (`10,000 cd/m²` absolute) or `ARIB STD-B67 (HLG)` into linear extended-range `f16` (`1.0` = SDR reference white, `> 1.0` = specular HDR highlights), query live display **EDR headroom** (`maxPotential` vs `current` headroom on resize/display move), and apply smooth knee/roll-off tone-mapping to the active `current_headroom` (`1.0` on SDR displays = clean SDR roll-off, `> 1.0` = preserved HDR highlights without hard clipping).
