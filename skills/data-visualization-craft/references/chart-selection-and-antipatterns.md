# Chart Selection Matrix, Anti-Pattern Replacements, Cartography & Scale Downsampling

## 1. Analytical Question $\to$ Grammar & Mark Selection

| Analytical Relationship | Preferred Mark / Grammar | Data-Size & Integrity Gate |
| --- | --- | --- |
| **1–2 scalar KPIs + recent trend** | Prose figure or KPI card + inline **sparkline** (`line` + terminal/extrema `dot`, `0` axes) | Always show current value, unit, comparison window, and baseline/target delta |
| **Exact lookup / mixed units** | Structured **`<table>`** (`tabular-nums` right-aligned figures, unit in header, rules/gaps every `3–5` rows) | Beats charts whenever readers compare exact decimals or heterogeneous units (`$`, `%`, `ms`) |
| **Magnitude / ranking across categories** | **Sorted horizontal `bar`** (`0` baseline) or **Cleveland `dot` + `rule` lollipop** | Sort by value/reducer (preserve natural order only for ordinal bins like age/severity); use Cleveland `dot` when values cluster far from `0` and full bars obscure tight deltas (with explicit non-zero range label) |
| **Paired before/after or target comparison** | **2-point slopegraph**, **dumbbell `dot`+`link`**, or **bullet `bar` + target `tick`** | Avoid grouped multi-bar clusters past `2–3` series (split into shared-axis small multiples) |
| **Continuous time series (`1..4` series)** | **`line`** + direct right-edge labels + baseline/threshold `rule` (`difference` mark for surplus/deficit between 2 curves) | Suppress point markers past `~50` samples; distinguish **missing-data gaps** (`defined` break or dashed gap segment) from actual `0` values |
| **Time series (`5+` series) or multi-metric** | **Shared-domain small multiples (`fy`/`fx`)** + optional faint gray all-series backdrop, or **horizon / ridgeline** for `15+` aligned series | Lock identical `x` (and `y` for comparable units) domains across facets; never plot `8+` colored spaghetti lines in one frame |
| **Part-to-whole (`1` static total)** | **Sorted horizontal `bar`** (`%` scale), single **`100%` stacked `bar`**, or **`10x10` `waffle`** (`1` cell = `1%`) | Over time, replace stacked bars/pies with `100%` stacked area (`<= 4` stable strata; put least volatile stratum on the `0` bottom baseline!) or faceted lines |
| **Distribution (`n < 20`..`50` observations)** | **Individual `tick` / jittered `dot` / `beeswarm` strip** + summary `median` tick | **Never** hide `n < 20` behind a boxplot or smooth KDE curve (fabricates continuity where samples don't exist) |
| **Distribution (`n >= 50` observations)** | **Histogram (`bin` + `rectY`, `0` gap between adjacent bins)**, **ECDF step curve**, **quantile/boxplot**, or faceted ridgelines | Audit histogram bin width (`Freedman–Diaconis` / domain-meaningful boundaries like `10ms`, `$50`); prefer ECDF or `difference`/faceted histograms over muddy alpha-overlapped dual histograms |
| **Joint correlation (`x` vs `y`)** | **`dot` scatter** (`n <= 2,000`) $\to$ **`hexbin` / 2D `rect` bin / `contour` / `raster`** (`n > 2,000`) + robust trend `line` (`LOESS` / regression + uncertainty band) | Encode optional 3rd quantitative variable by **circle area** ($r = r_{\max}\sqrt{v / v_{\max}}$), never radius |
| **Sequential additive bridge (`start -> deltas -> end`)** | **`waterfall` (`rectY` anchored across running cumulative `y1 -> y2`, `0` baseline included)** | Connect steps with subtle `rule` connectors and direct signed delta labels (`+14`, `-6`) |
| **Uncertainty & forecasts** | **Fan / nested quantile `area` bands** (`50%` + `80%/95%` intervals) or **`rule` error bars** with explicit semantic caption (`95% CI` vs `IQR` vs `±1 SD`) | Never leave shaded error bands unlabeled; visually separate historical actuals (solid) from forecast projections (dashed/shaded) |

## 2. Anti-Pattern Ledger & Quantitative Integrity Traps

1. **Truncated bar/area baselines**: clipping a bar axis to `[92, 100]` inflates visual ratios ($\text{Lie Factor} = \frac{\Delta_{\text{graphic}}}{\Delta_{\text{data}}} \gg 1$). **Fix**: include `0` on every `bar`/`area`/`waterfall`, or switch to a clearly range-labeled **Cleveland `dot` / `line` plot** where position—not bar length—carries the encoding.
2. **Dual Y-axes**: rescaling or shifting $Y_2$ moves line crossover points arbitrarily and invites spurious causation claims. **Fix**: stack two **shared-X panels** (`height` weighted e.g. `60/40` if one is primary), or plot **`normalize`d indexed change** ($y(t) / y(t_0) - 1$) on a single `%` axis.
3. **3D marks, exploded pies & radial gauges**: perspective foreshortening, radial arc-angle misjudgment, and wasted canvas ink degrade accuracy. **Fix**: sorted 2D horizontal bars, `10x10` waffle, or KPI + bullet target bar.
4. **Log-scale traps**: logarithmic axes represent **multiplicative ratios** (`1 -> 10 -> 100`, equal distance = equal $\times k$ factor) and **cannot include `0` or negative values** ($\log(0)$ undefined; silently adding `+1` without disclosure distorts `[0..5]` ratios). **Fix**: use log scales only when data spans `>= 2–3` orders of magnitude with multiplicative dynamics, label major power ticks explicitly (`1`, `10`, `100`, `1K`) with minor multiplicative ticks, and never draw filled `bar` marks on a log baseline (use `dot` or `line` marks).
5. **Stacked-area / stacked-bar middle-stratum illusion**: only the **bottom series** rests on a flat `0` baseline; volatile bottom strata cause upper bands to wave up and down even when their own values are flat, and human perception measures **perpendicular thickness** between steep curves rather than vertical $\Delta y$. **Fix**: put the most stable/primary series on the bottom `0` baseline, cap stacked strata at `<= 4`, or split individual strata into **shared-Y small multiples**.
6. **Cumulative vs. instantaneous confusion**: monotonically rising cumulative curves hide turning points and rate drops. **Fix**: plot instantaneous/per-interval rate alongside or instead of cumulative totals, and state `"Cumulative"` vs `"Daily / Per-interval"` directly in the title/subtitle.

## 3. Spatial & Cartographic Integrity

- **Area-bias & denominator trap (` choropleth == rates/densities only `)**: large rural polygons dominate visual ink while dense urban districts vanish into `2px` slivers. **Never** shade a choropleth with raw extensive counts (total sales, total cases, population—which merely redraws a population/land-area map). Normalize to **intensive rates or densities** (`per 100k residents`, `% share`, `per km²`), and flag or empirical-Bayes shrink **noisy small-denominator regions** (`n < 30`) so tiny counties don't dominate both top and bottom extremes by variance alone.
- **Alternative spatial encodings**:
  - When **raw total magnitude at locations** matters $\to$ **area-scaled proportional symbol dots** ($r \propto \sqrt{v}$, translucent fill + crisp stroke, sorted largest-behind-smallest so big circles don't occlude small ones) or **Dorling / hex / tile grid cartograms** giving each administrative unit equal area.
  - When **precise rank comparison** matters more than geographic adjacency $\to$ pair or replace the map with a **ranked horizontal bar chart**.
- **Projection & classification**: use **equal-area projections** (`Equal Earth`, `Albers Equal-Area Conic`, `Lambert Azimuthal Equal-Area`) for thematic choropleths—**never** conformal `Web Mercator` (`EPSG:3857`) at continental/global scale (inflates Greenland/high latitudes by `> 10x`). Choose binned vs continuous color breaks intentionally (`quantile` hides magnitude skew across unequal widths; `equal-interval` leaves skewed tails empty; prefer domain-meaningful thresholds or perceptual `Jenks`/log-spaced breaks with a histogram-annotated color legend).

## 4. High-Density Rendering, Downsampling & Universal Library Reset

- **SVG vs. Canvas vs. WebGPU mark thresholds**:
  - `<= 1,000` marks: declarative **SVG** (crisp vector text, simple DOM `aria`/focus nodes).
  - `1,000 – 50,000` marks: **hybrid `<canvas>` marks + HTML/SVG axes, annotations, crosshair & accessible summary overlay** (scale `<canvas>` backing buffer by `devicePixelRatio` so HiDPI strokes stay razor-sharp).
  - `50,000 – 10,000,000+` marks: **server/worker pre-aggregation (`bin` / `hexbin` / `raster` density grid)** or **instanced WebGPU** (`gpu-rendering-craft`).
- **Spike-preserving time-series downsampling (`0` naive `i % step == 0` stride)**:
  - Uniform stride sampling (`data.filter((_, i) => i % k === 0)`) acts as an un-antialiased box sampler that **silently deletes single-sample error bursts, outage cliffs, and p99 latency spikes**—causing a zoomed-out monitoring chart to look healthy until zoomed in!
  - **Min/Max Pixel-Bucket Envelope** (preferred for observability, telemetry, audio waveforms, and financial OHLC): partition the visible X range into $W$ pixel-width buckets ($\approx 1$ bucket per CSS pixel) and emit `(first, min, max, last)` ordered by timestamp per bucket ($\le 4W$ vertices). Guarantees **`100%` preservation of vertical extrema spikes** at every zoom level in $O(N)$ single-pass time.
  - **Largest-Triangle-Three-Buckets (`LTTB`)** (preferred for smooth single-line overview curves up to `~2W` points): selects the point in each bucket maximizing effective triangle area with neighboring buckets, preserving local visual shape and peaks far better than mean-averaging or uniform stride (pair with explicit anomaly/peak markers if single-tick impulse spikes are safety-critical).
- **Universal 10-point library default reset** (apply regardless of charting library—Observable Plot, D3, ECharts, Chart.js, Recharts, Vega-Lite, Matplotlib):
  1. Remove top and right axis spines/borders.
  2. Disable vertical gridlines; mute horizontal gridlines to `0` or `<= 0.12` alpha (`3–5` ticks max).
  3. Set default context series to neutral gray; apply `1–2` `OKLCH` accents only to focal series/thresholds.
  4. Replace detached legend box with direct end-of-line / bar-end labels whenever `<= 4–5` series fit.
  5. Enforce `0` baseline on every bar, column, area, and waterfall scale.
  6. Enable `tabular-nums` and compact human-readable tick formatting (`Intl.NumberFormat` `notation: "compact"`), putting units in title/subtitle or top tick.
  7. Switch to horizontal bars whenever category labels exceed horizontal tick width (`0` `45°/90°` rotated labels).
  8. Disable gratuitous initial load animations on data dashboards (`0ms` render on filter/brush updates; `prefers-reduced-motion` respected everywhere).
  9. Lock shared domains (`sharex`/`sharey`) across all small-multiple facets.
  10. Attach finding-oriented `aria-label` + keyboard/touch-accessible crosshair (`>= 44x44px` hit zone, `0` hover-only data lockouts) + expandable/sr-only summary `<table>`.
