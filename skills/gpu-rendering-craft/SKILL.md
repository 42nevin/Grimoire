---
name: gpu-rendering-craft
description: "Design and audit WebGPU, wgpu, and Metal 2D/3D/compute pipelines: async CPU-GPU frame pipelining, buffer/texture upload alignment, WGSL memory layout, sRGB/linear surfaces, error scopes, device-loss recovery, and headless golden verification."
---

# GPU Rendering Craft

Ref: [Upload rings, hardware alignments, WGSL layout & headless readback](references/uploads-alignment-and-readback.md). Companions: `first-principles-axiomatic-design`, `find-code-optimization-opportunities`, `media-and-color-pipeline`, `rust-craft`, `typescript-craft`, `apple-workflow`.

## 1. Asynchronous CPU–GPU Pipelining & Pipeline Caching

- **Zero synchronous stalls in the frame loop**: CPU command recording runs `1–2` frames ahead of GPU execution. **Never** block the render loop on `device.poll(Wait)`, synchronous command-buffer completion, or `await buffer.mapAsync(...)` before encoding the next frame—rotate `2–3` in-flight staging/readback slots and process `mapAsync` callbacks asynchronously when ready.
- **Precompile pipelines & explicit `BindGroupLayout`s**: create shaders, `BindGroupLayout`s, and `RenderPipeline`/`ComputePipeline`s during load/warmup (using async compilation where available) rather than lazily on first draw (causes shader-compile frame stutter). Group bindings by update frequency (`@group(0)` per-frame camera/globals, `@group(1)` per-pass/material, `@group(2)` per-draw or dynamic offset), and define **explicit `BindGroupLayout`s** whenever bind groups are shared across pipelines—**avoid `layout: 'auto'`** on multi-pipeline passes (`'auto'` prunes dead bindings per shader, making identical resources layout-incompatible across pipelines). Reuse immutable `RenderBundle`s only when draw topology and resource set are static across frames.

## 2. Buffer Uploads, Hardware Alignment & WGSL Layout Traps

- **Choose the right upload path**:
  - *Write-once static geometry/LUTs*: `createBuffer({ mappedAtCreation: true })` → write → `unmap()` (eliminates an extra staging copy; note `GPUTexture` has no `mappedAtCreation`).
  - *Per-frame uniforms & dynamic data*: prefer **`queue.writeBuffer`** (especially across Wasm/JS or unified memory, avoiding extra staging copies) or a ring-buffered **`StagingBelt`** (`MAP_WRITE | COPY_SRC` chunks recycled on post-`submit` `mapAsync`). Pack small per-draw uniforms into **one buffer** indexed via `256`-byte aligned dynamic offsets (`minUniformBufferOffsetAlignment` / `minStorageBufferOffsetAlignment = 256`).
  - *Indirect draws/dispatches*: pack all `drawIndirect` / `drawIndexedIndirect` / `dispatchWorkgroupsIndirect` structs into **one shared `INDIRECT` buffer** with byte offsets—splitting across hundreds of tiny `INDIRECT` buffers forces browsers/validation layers to inject per-buffer validation dispatches and barriers.
- **Hardware & WGSL alignment invariants**:
  - **`COPY_BYTES_PER_ROW_ALIGNMENT = 256`**: `bytesPerRow` in `copyBufferToTexture` and `copyTextureToBuffer` **must be padded to a multiple of `256` bytes** (`align_to(width * bpp, 256)`). Un-pad or stride-step rows when copying to/from tightly packed CPU RGBA buffers (`writeTexture` handles unpadded CPU inputs for one-off uploads).
  - **WGSL `vec3` `16`-byte alignment trap**: in WGSL `uniform` and `storage` buffers, `vec3<f32>` has `size = 12` **but `align = 16`** (`array<vec3<f32>>` stride is `16B`, silently corrupting tightly packed `12B` `[f32; 3]` CPU vertex/storage arrays!). Use `vec4<f32>`, scalar arrays `array<f32>` (`base + 3u * i + 0..2`), or `const` size/offset assertions matching host `#[repr(C)]` structs; remember `uniform` array elements require `>= 16B` stride (use `var<storage, read>` for packed scalar/struct arrays and guard OOB thread IDs `if (gid.x >= count) { return; }`).

## 3. Surface sRGB/Alpha, Scoped Errors & Device Loss

- **No double-gamma on `*Srgb` targets**: render targets with `*Srgb` view formats (`Bgra8UnormSrgb`, `Rgba8UnormSrgb`) convert **linear shader outputs to sRGB automatically on write** (and `*Srgb` sampled textures decode sRGB-to-linear automatically on sample). Output **premultiplied linear light** from fragment shaders—applying manual `pow(rgb, 1.0/2.2)` to an `*Srgb` attachment double-gammas and washes out the frame. Re-import transient external video textures (`GPUExternalTexture`) every frame rather than caching across tasks.
- **Debug labels, non-awaiting `ErrorScope`s & device loss**: label every GPU object (`label`) and bracket passes with `pushDebugGroup`/`popDebugGroup`. Bracket suspect synchronous setup/encode blocks with `pushErrorScope`/`popErrorScope`, **never awaiting an unrelated `Promise` while an error scope is open** (concurrent tasks interleave into the open scope!). Attach `uncapturederror` and `device.lost` immediately upon creation (`device.lost` can already be resolved before `requestDevice` resolves); query `adapter.limits` when requesting device limits, clamp surface/texture reconfiguration dimensions to `clamp(1, device.limits.maxTextureDimension2D)` (`8192` core / `4096` WebGPU compatibility mode), and recover from `device.lost` by rebuilding from CPU state with a bounded retry cap (test via `device.destroy()`).

## 4. Headless Offscreen & Golden-Image Verification

- Verify shaders and 2D/compute passes headlessly: render into an offscreen texture → `copyTextureToBuffer` (`256B`-aligned `bytesPerRow`) → `MAP_READ` buffer → strip row padding → assert both **invariant math checks** and **bounded golden-image tolerances** (`max_channel_delta` + `<= epsilon` outlier pixel fraction across Metal/Vulkan/DX12/software adapters) with backend validation and resource zero-init checks enabled.
