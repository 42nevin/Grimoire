# Codec State Machines, A/V Sync Recovery & Color/HDR Formulas

## 1. Codec `send`/`receive`, Drain & Seek Checklist

| State / Event | Required Call Sequence | Common Bug to Reject |
| --- | --- | --- |
| Normal packet | `send_packet(pkt)` → `while receive_frame(f) == 0 { emit(f); unref(f); }` (stop inner loop on `AVERROR(EAGAIN)`) | Assuming `1` packet produces `1` frame, or failing to loop `receive_frame` until `EAGAIN` |
| `send_packet` returns `AVERROR(EAGAIN)` | Drain `receive_frame` until `EAGAIN`, then **re-call `send_packet(pkt)` with the same `pkt`** before `av_packet_unref(pkt)` | Calling `av_packet_unref` on `EAGAIN` (silently drops compressed B/P frame → corruption artifacts) |
| Stream EOF | `send_packet(NULL)` once → loop `receive_frame` until `AVERROR_EOF` → drain `swr_convert(..., NULL, 0)` & filter sinks | Halting decode as soon as `av_read_frame` returns `AVERROR_EOF` (truncates last `0.2–1.0 s` of media) |
| User Seek | `gen += 1` → seek demuxer (`AVSEEK_FLAG_BACKWARD`, allow preroll) → flush codecs and reset delayed state → reject all old-generation work through display → discard pre-target output → re-anchor to master | Delayed completions from old workers; resuming on the old timeline |
| `> 8` audio channels (planar) | Read channel planes from `frame->extended_data[ch]` (`0 <= ch < ch_layout.nb_channels`) | Indexing `frame->data[ch]` (`AV_NUM_DATA_POINTERS == 8`, OOB/NULL on 9.1/Atmos bed+objects!) |
| Hardware decode (`VideoToolbox` / `VAAPI` / `D3D11VA`) | Bind GPU texture (`CVPixelBuffer` / `IOSurface` / `VASurface`) directly to shader YUV->linear pass; copy to CPU via `av_hwframe_transfer_data` **only** for CPU filters/readback | Round-tripping 4K60 10-bit `P010` frames through PCIe/CPU RAM on every frame |

## 2. A/V Clock, Route-Hotplug & Geometry Invariants

- **Rescaling invariant**: convert `pts` from `tb_src` to `tb_dst` via `av_rescale_q_rnd(pts, tb_src, tb_dst, AV_ROUND_NEAR_INF | AV_ROUND_PASS_MINMAX)`. For rational citations `[start, end)` stored in storage/notes, normalize `(num, den)` by `gcd(|num|, den)` (`den > 0`) so equality and ordering compare exact cross-multiplied 128-bit products (`a.num * b.den <=> b.num * a.den`).
- **Sync edge cases**: an external sync contract overrides the ordinary consumption clock. Re-anchor the accepted post-seek generation to the active master before unmuting or display.
  - *Device hotplug (HDMI / AirPods) & sample-rate switch*: capture current rational media position at route-change notification, rebuild audio output graph + `swresample` context for the new hardware `(sample_rate, ch_layout)`, and re-seed the ring-buffer base timestamp without snapping video backward.
  - *Host sleep / wake*: monotonic clocks (`CLOCK_MONOTONIC` vs `CLOCK_UPTIME_RAW` / `mach_continuous_time`) differ on whether sleep time advances—clamp frame delta spikes (`> 250 ms`) and re-anchor wall-to-audio clock offset on wake or resume.
  - *Pause / step*: distinguish explicit pause, buffer-underrun stall, and background window occlusion with a closed state enum (`Playing(gen)`, `Paused(pts)`, `Seeking(gen, target_pts)`, `Ended`) so transient route/seek transitions never fire spurious extra pause events.
- **Display Aspect Ratio & Rotation**:
  - Crop `visible_w = width - (crop_left + crop_right)`, `visible_h = height - (crop_top + crop_bottom)`.
  - Apply `SAR` (`sar = sar.num > 0 && sar.den > 0 ? sar : 1/1`): `unrotated_dar = (visible_w * sar.num) / (visible_h * sar.den)`.
  - Inspect `AV_PKT_DATA_DISPLAYMATRIX` (`av_display_rotation_get`): apply rotation/flip in the vertex/UV transform and swap layout box aspect ratio (`1 / unrotated_dar`) on `±90°` / `±270°`.

## 3. Color Space, `OKLCH` & HDR/EDR Pipeline

1. **Decode YUV → Linear RGB**:
   - Expand limited range (`Y: [16..235] * 2^(b-8)`, `CbCr: [16..240] * 2^(b-8)`) vs full range (`[0..2^b - 1]`) *before* applying the exact `BT.601` / `BT.709` / `BT.2020-NCL` matrix and chroma-siting offset (`left` vs `center`).
   - Apply EOTF (`sRGB` piecewise, `BT.1886`, `PQ` ST.2084, or `HLG` OOTF) → **linear RGB** in working primaries, then convert primaries (`3x3` chromatic-adaptation matrix if source != working gamut) and **premultiply by $\alpha$** before any filtering or UI overlay.
2. **`OKLCH` Gamut Mapping (CSS Color 4)**:
   - If target RGB after `OKLCH -> OKLab -> LMS^3 -> linear target RGB` lies within `[0, 1]^3`, emit directly; if `L >= 1` emit white, `L <= 0` emit black.
   - Otherwise binary-search $C \in [0, C_{\text{orig}}]$ keeping $(L, h)$ fixed until the clipped target RGB is within perceptual JND ($\Delta E_{OK}(\text{oklab}(L, C, h), \text{oklab}(\text{clip}(\text{rgb}))) < 0.02$).
3. **HDR / EDR Headroom**:
   - Normalize linear SDR diffuse white to `1.0` (e.g., `203 cd/m²` ITU-R BT.2408 reference white for `PQ` → `linear = pq_nits / 203.0`).
   - Query live display `headroom = max(1.0, current_edr_headroom)`: keep `[0, knee]` (`knee < headroom`) `1:1` linear so SDR UI colors stay unshifted, and roll `[knee, peak_source]` smoothly into `[knee, headroom]` (`f16` render target).
