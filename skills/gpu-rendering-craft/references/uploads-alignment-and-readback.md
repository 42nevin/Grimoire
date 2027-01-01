# GPU Upload Strategies, Hardware Alignments, WGSL Layout & Headless Readback

## 1. Hardware Alignment & Limit Constants (WebGPU / `wgpu` Baseline)

| Operation / Resource | Mandatory Alignment / Stride | Failure Symptom When Violated |
| --- | --- | --- |
| `mapAsync` range `offset` / `size`, `writeBuffer` `bufferOffset` / `size`, `copyBufferToBuffer` | `offset % 4 == 0` (`MAP_ALIGNMENT` varies; `COPY_BUFFER_ALIGNMENT = 4`), `size % 4 == 0` | Validation error / panic (`unaligned copy or map size`) |
| `copyBufferToTexture` / `copyTextureToBuffer` `bytesPerRow` | **`256` bytes** (`COPY_BYTES_PER_ROW_ALIGNMENT = 256`, required whenever `copySize.height > 1` or `depthOrArrayLayers > 1`) | Validation error, or diagonal/sheared image on readback if `256B` row padding is not stripped |
| Dynamic uniform / storage bind offset | **`256` bytes** (`minUniformBufferOffsetAlignment` / `minStorageBufferOffsetAlignment` baseline; query adapter limits if tighter) | Validation error on `setBindGroup(..., dynamicOffsets)` |
| WGSL `vec2<f32>` / `vec3<f32>` / `vec4<f32>` | `(size=8, align=8)` / **`(size=12, align=16)`** / `(size=16, align=16)` | `vec3` followed by `f32` packs into `16B`, **but** `array<vec3<f32>>` has stride `16B` (corrupts `12B`-strided CPU `[f32; 3]` buffers!) |
| WGSL `var<uniform>` struct / array | Array element stride `>= 16B`; max binding size baseline `64 KiB` | Compile error on `array<f32, N>` in `uniform` (pack into `array<vec4<f32>, N/4>` or use `var<storage, read>`) |
| `GPUTexture` dimensions (`0x0` window minimize/resize) | `1 <= width, height <= device.limits.maxTextureDimension2D` (request limits from `adapter.limits`; `8192` core baseline, `4096` in WebGPU compatibility mode) | `configure()` / `createTexture()` validation crash on `0x0` minimize or exceeding negotiated device/compat limit |

## 2. Buffer Upload & Indirect-Batching Decision Table

| Data Pattern | Optimal Pattern | Why Alternatives Lose |
| --- | --- | --- |
| Load-once mesh / glyph atlas / LUT | `createBuffer({ size, usage, mappedAtCreation: true })` → `getMappedRange()` → `unmap()` | Avoids allocating a separate persistent staging buffer; safe even without `MAP_WRITE` usage! |
| Per-frame camera / pass / UI draw uniforms | One consolidated `UNIFORM | COPY_DST` buffer updated via **1 batched `queue.writeBuffer`** + `256B` dynamic offsets | Eliminates hundreds of `createBuffer` / `createBindGroup` calls per frame |
| Streaming variable-size geometry / glyph uploads (native `wgpu` / Metal) | Ring-buffered **`StagingBelt`** (`MAP_WRITE | COPY_SRC` chunks; `belt.finish()` before `queue.submit()` + `belt.recall()` after submit, or `belt.finish_and_recall_on_submit(encoder)`) | Keeps CPU & GPU pipelined with zero heap churn once steady-state ring capacity is reached |
| Pure parametric / procedural animation or particle integration | Compute shader writing directly to `STORAGE | VERTEX` buffer on GPU | Eliminates CPU->PCIe/bus bandwidth completely |
| Multi-draw GPU culling / indirect rendering | Pack all `16B`/`20B` indirect structs into **one `STORAGE | INDIRECT | COPY_DST` buffer** addressed by `indirectOffset` | Separate per-object `INDIRECT` buffers trigger $O(N)$ driver/browser validation passes and pipeline barriers |

## 3. Error Scopes, Device Loss & Headless Readback Protocol

- **Safe `ErrorScope` bracketing**:
  - Push scopes (`validation`, `out-of-memory`, `internal`) synchronously right before the operation and call `const errPromise = device.popErrorScope()` **before** any `await`, then `await errPromise` afterward—spanning an `await` while the scope stack is open captures unrelated concurrent GPU calls and corrupts scope nesting.
- **Resilient `device.lost` recovery**:
  - Attach `device.lost.then(...)` immediately upon device creation (a device can even start lost!). Ignore intentional `reason === 'destroyed'` during teardown; otherwise discard dead pipelines/buffers/textures (do **not** reuse handles across devices), request a fresh adapter/device, rebuild state from CPU source-of-truth, and halt after `<= 2` consecutive losses with a clear fallback/error banner.
- **Headless Golden-Image Readback**:
  1. Render into `TEXTURE_BINDING | RENDER_ATTACHMENT | COPY_SRC` (`Rgba8UnormSrgb` or `Rgba16Float`).
  2. Compute `padded_bpr = ((width * bpp + 255) // 256) * 256`; encode `copyTextureToBuffer` into `COPY_DST | MAP_READ` buffer of size `padded_bpr * height`; `queue.submit(...)`.
  3. Wait for `mapAsync(READ)` outside any real-time loop; slice each row `row * padded_bpr .. row * padded_bpr + width * bpp` before unmapping (`unmap()` invalidates mapped slices immediately!).
  4. Compare against versioned golden PNG/EXR using `(per_channel_abs_tol, max_outlier_ratio)` + positive non-blank pixel count (`non_background_pixels > 0`, defeating vacuous clear-color passes).
