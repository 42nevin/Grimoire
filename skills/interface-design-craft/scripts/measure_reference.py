#!/usr/bin/env python3
"""Sample reference UI image palette medians, normalized layout proportions, and cropped assets.

Zero-dependency Python 3 stdlib implementation for 8-bit non-interlaced PNG files
(automatically uses Pillow when installed to support JPEG/WebP as well).

Examples:
  python3 scripts/measure_reference.py design.png \
    --color canvas=40,20,80,30 --color cta=1180,920,160,40 \
    --box hero_col=48,176,464,696 --css-width 1440

  python3 scripts/measure_reference.py design.png \
    --extract focal_art=548,348,440,428 --white-to-alpha --out-dir assets/extracted

  python3 scripts/measure_reference.py --manifest manifest.json --out-dir measured/
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import json
import math
import struct
import sys
import zlib
from pathlib import Path
from statistics import median

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None


class SimpleRGBAImage:
    """Pure Python 3 stdlib 8-bit non-interlaced PNG reader and writer."""

    def __init__(self, width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> None:
        self.width = width
        self.height = height
        self.size = (width, height)
        self._pixels = pixels

    @classmethod
    def open_bytes(cls, data: bytes, rows: int | None = None) -> "SimpleRGBAImage":
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("Pillow is not installed; stdlib fallback supports PNG inputs only")
        pos = 8
        width = height = bit_depth = color_type = interlace = None
        idat = bytearray()
        palette: list[tuple[int, int, int]] = []
        trns = b""
        while pos + 8 <= len(data):
            length = struct.unpack(">I", data[pos : pos + 4])[0]
            chunk_type = data[pos + 4 : pos + 8]
            chunk_data = data[pos + 8 : pos + 8 + length]
            pos += 12 + length
            if chunk_type == b"IHDR":
                width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk_data)
            elif chunk_type == b"PLTE":
                palette = [
                    (chunk_data[i], chunk_data[i + 1], chunk_data[i + 2])
                    for i in range(0, len(chunk_data), 3)
                ]
            elif chunk_type == b"tRNS":
                trns = chunk_data
            elif chunk_type == b"IDAT":
                idat.extend(chunk_data)
            elif chunk_type == b"IEND":
                break
        if not width or not height or bit_depth != 8 or interlace != 0 or color_type not in (0, 2, 3, 4, 6):
            raise ValueError("Unsupported PNG encoding for stdlib decoder (expected 8-bit non-interlaced PNG)")
        channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
        bpp = channels
        stride = width * bpp
        raw = zlib.decompress(bytes(idat))
        real_height = height
        if rows is not None:
            if isinstance(rows, bool) or not isinstance(rows, int) or rows < 0:
                raise ValueError("rows must be a non-negative integer")
            if len(raw) != height * (stride + 1) or any(v > 4 for v in raw[:: stride + 1]):
                raise ValueError("corrupt PNG scanline filter bytes")
            height = min(height, rows)
        recon = bytearray(height * stride)
        in_pos = 0
        for y in range(height):
            ftype = raw[in_pos]
            in_pos += 1
            row_start = y * stride
            prev_start = (y - 1) * stride
            for x in range(stride):
                val = raw[in_pos]
                in_pos += 1
                a = recon[row_start + x - bpp] if x >= bpp else 0
                b = recon[prev_start + x] if y > 0 else 0
                c = recon[prev_start + x - bpp] if (x >= bpp and y > 0) else 0
                if ftype == 1:
                    val = (val + a) & 0xFF
                elif ftype == 2:
                    val = (val + b) & 0xFF
                elif ftype == 3:
                    val = (val + ((a + b) >> 1)) & 0xFF
                elif ftype == 4:
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    val = (val + pr) & 0xFF
                recon[row_start + x] = val
        pixels: list[tuple[int, int, int, int]] = []
        for i in range(width * height):
            off = i * bpp
            if color_type == 6:
                pixels.append((recon[off], recon[off + 1], recon[off + 2], recon[off + 3]))
            elif color_type == 2:
                pixels.append((recon[off], recon[off + 1], recon[off + 2], 255))
            elif color_type == 4:
                g = recon[off]
                pixels.append((g, g, g, recon[off + 1]))
            elif color_type == 0:
                g = recon[off]
                pixels.append((g, g, g, 255))
            elif color_type == 3:
                idx = recon[off]
                r, g, b = palette[idx] if idx < len(palette) else (0, 0, 0)
                alpha = trns[idx] if idx < len(trns) else 255
                pixels.append((r, g, b, alpha))
        return cls(width, real_height, pixels)

    def getpixel(self, xy: tuple[int, int]) -> tuple[int, int, int, int]:
        x, y = xy
        return self._pixels[y * self.width + x]

    def crop(self, box: tuple[int, int, int, int]) -> "SimpleRGBAImage":
        x0, y0, x1, y1 = box
        out: list[tuple[int, int, int, int]] = []
        for y in range(y0, y1):
            row = y * self.width
            out.extend(self._pixels[row + x0 : row + x1])
        return SimpleRGBAImage(x1 - x0, y1 - y0, out)

    def getdata(self) -> list[tuple[int, int, int, int]]:
        return list(self._pixels)

    def to_png_bytes(self) -> bytes:
        def chunk(kind: bytes, payload: bytes) -> bytes:
            return (
                struct.pack(">I", len(payload))
                + kind
                + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
            )

        rows = bytearray()
        for y in range(self.height):
            rows.append(0)
            row = y * self.width
            for x in range(self.width):
                rows.extend(self._pixels[row + x])
        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 6, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(rows)))
            + chunk(b"IEND", b"")
        )


def load_rgba(source: Path):
    if Image is not None:
        with Image.open(source) as original:
            return original.convert("RGBA")
    return SimpleRGBAImage.open_bytes(source.read_bytes())


def encode_png_bytes(im) -> bytes:
    if hasattr(im, "to_png_bytes"):
        return im.to_png_bytes()
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def get_opaque_pixels(crop) -> list[tuple[int, int, int, int]]:
    if hasattr(crop, "get_flattened_data"):
        return [p for p in crop.get_flattened_data() if p[3] == 255]
    return [p for p in crop.getdata() if p[3] == 255]


def apply_alpha_cleanup(
    crop,
    *,
    white_to_alpha: bool = False,
    threshold: int = 248,
    key_color: str | None = None,
    key_threshold: int = 28,
    feather: int = 12,
    despill: bool = False,
):
    if not white_to_alpha and not key_color:
        return crop
    w, h = crop.size
    raw = list(crop.getdata())
    kr = kg = kb = 0
    if key_color:
        cleaned = key_color.strip().lstrip("#")
        if len(cleaned) != 6:
            raise ValueError("key_color must be a 6-digit hex color such as #00FF00")
        kr, kg, kb = int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)
    updated: list[tuple[int, int, int, int]] = []
    for red, green, blue, alpha in raw:
        if key_color:
            dist = ((red - kr) ** 2 + (green - kg) ** 2 + (blue - kb) ** 2) ** 0.5
            if dist <= key_threshold:
                alpha = 0
            elif feather > 0 and dist <= key_threshold + feather:
                alpha = max(0, min(alpha, int(alpha * (dist - key_threshold) / feather)))
            if despill and alpha > 0:
                excess = green - max(red, blue)
                if excess > 0:
                    edge_factor = 1.0 - (alpha / 255.0)
                    green = max(max(red, blue), green - int(excess * (0.72 + 0.28 * edge_factor)))
        if white_to_alpha and alpha > 0:
            bright = max(red, green, blue)
            if red >= threshold and green >= threshold and blue >= threshold:
                alpha = 0
            elif feather > 0 and bright >= threshold - feather:
                alpha = max(0, min(alpha, int(alpha * (threshold - bright + feather) / feather)))
        updated.append((red, green, blue, alpha))
    if Image is not None:
        out = Image.new("RGBA", (w, h))
        out.putdata(updated)
        return out
    return SimpleRGBAImage(w, h, updated)


def positive(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return float(value)


def integer(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def box_checked(box, size: tuple[int, int]) -> tuple[int, int, int, int]:
    if not isinstance(box, list) or len(box) != 4:
        raise ValueError("box must be [x, y, width, height]")
    x, y, w, h = [integer(v, "box coordinate") for v in box]
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > size[0] or y + h > size[1]:
        raise ValueError(f"region {box} out of bounds for image {size[0]}x{size[1]}")
    return x, y, w, h


def distribution(values: list[int]) -> dict[str, float]:
    ordered = sorted(values)

    def quantile(p: float) -> float:
        pos = (len(ordered) - 1) * p
        lo, hi = math.floor(pos), math.ceil(pos)
        return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo), 3)

    return {"median": quantile(0.5), "p10": quantile(0.1), "p90": quantile(0.9)}


def measure_data(
    data: dict,
    *,
    base_dir: Path,
    out: Path | None = None,
    manifest_bytes: bytes | None = None,
    allow_existing_out: bool = False,
) -> dict:
    source = (base_dir / data["reference"]).resolve()
    if not source.is_file():
        raise ValueError(f"reference image not found: {source}")

    def valid_box(b) -> bool:
        return (
            isinstance(b, list)
            and len(b) == 4
            and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in b)
        )

    regs = data.get("regions", [])
    fast = (
        not out
        and Image is None
        and set(data) <= {"reference", "regions", "css_viewport_width"}
        and isinstance(regs, list)
        and all(
            isinstance(r, dict)
            and r.get("kind") in ("color", "box")
            and (r.get("kind") != "color" or valid_box(r.get("box")))
            for r in regs
        )
        and not data.get("vertical_scans")
    )
    if fast:
        rows = max((r["box"][1] + r["box"][3] for r in regs if r.get("kind") == "color"), default=0)
        im = SimpleRGBAImage.open_bytes(source.read_bytes(), rows)
    else:
        im = load_rgba(source)

    css_width = data.get("css_viewport_width")
    factor = positive(css_width, "css_viewport_width") / im.width if css_width is not None else None
    regions: list[dict] = []
    names: set[str] = set()

    def take_name(item: dict) -> str:
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("region names must be non-empty and unique")
        names.add(name)
        return name

    extracted_files: list[tuple[Path, bytes]] = []
    for item in data.get("regions", []):
        name = take_name(item)
        kind = item.get("kind", "box")
        if kind not in ("box", "color", "extract"):
            raise ValueError("kind must be one of: box, color, extract")
        x, y, w, h = box_checked(item["box"], im.size)
        default_btype = "sample" if kind == "color" else "element"
        box_type = item.get("box_type", default_btype)
        if box_type not in ("element", "ink", "sample") or (kind == "color" and box_type != "sample"):
            raise ValueError("box_type must be element, ink, or sample (color regions require sample)")
        region: dict = {
            "name": name,
            "kind": kind,
            "box_type": box_type,
            "box": [x, y, w, h],
            "normalized_box": [
                round(x / im.width, 6),
                round(y / im.height, 6),
                round(w / im.width, 6),
                round(h / im.height, 6),
            ],
            "aspect_ratio": round(w / h, 4),
        }
        if factor is not None:
            region["css_box"] = [round(v * factor, 3) for v in (x, y, w, h)]
        if "selector" in item:
            region["selector"] = item["selector"]
        if "group" in item:
            if box_type != "element":
                raise ValueError("group repetition metrics require box_type='element'")
            if not isinstance(item["group"], str) or not item["group"].strip():
                raise ValueError("group must be a non-empty string")
            region["group"] = item["group"]
        if kind == "color":
            inset = integer(item.get("inset", 0), "inset")
            if inset < 0 or inset * 2 >= min(w, h):
                raise ValueError("inset collapses color sampling box")
            crop = im.crop((x + inset, y + inset, x + w - inset, y + h - inset))
            pixels = get_opaque_pixels(crop)
            if not pixels:
                raise ValueError(f"region '{name}' contains zero opaque pixels")
            channels = [distribution([p[c] for p in pixels]) for c in range(3)]
            rgb = [round(c["median"]) for c in channels]
            region["color"] = {
                "median_hex": "#" + "".join(f"{v:02X}" for v in rgb),
                "rgb_channels": channels,
                "opaque_samples": len(pixels),
                "max_channel_p90_minus_p10": round(max(c["p90"] - c["p10"] for c in channels), 3),
            }
        if kind == "extract" or item.get("extract"):
            crop = im.crop((x, y, x + w, y + h))
            crop = apply_alpha_cleanup(
                crop,
                white_to_alpha=bool(item.get("white_to_alpha", False)),
                threshold=int(item.get("threshold", 248)),
                key_color=item.get("key_color"),
                key_threshold=int(item.get("key_threshold", 28)),
                feather=int(item.get("feather", 12)),
                despill=bool(item.get("despill", False)),
            )
            target_dir = out if out is not None else base_dir
            out_file = target_dir / f"{name}.png"
            extracted_files.append((out_file, encode_png_bytes(crop)))
            region["extracted_file"] = str(out_file)
        regions.append(region)

    groups: list[dict] = []
    for gname in sorted({r["group"] for r in regions if "group" in r}):
        members = sorted([r for r in regions if r.get("group") == gname], key=lambda r: r["box"][0])
        if len(members) < 2:
            raise ValueError("repeated group requires at least 2 regions")
        gaps = [b["box"][0] - (a["box"][0] + a["box"][2]) for a, b in zip(members, members[1:])]
        groups.append(
            {
                "name": gname,
                "members": [r["name"] for r in members],
                "x_gaps": gaps,
                "median_width": median([r["box"][2] for r in members]),
                "median_height": median([r["box"][3] for r in members]),
                "median_gap": median(gaps),
                "y_spread": max(r["box"][1] for r in members) - min(r["box"][1] for r in members),
                "width_spread": max(r["box"][2] for r in members) - min(r["box"][2] for r in members),
            }
        )

    scans: list[dict] = []
    for spec in data.get("vertical_scans", []):
        name = take_name(spec)
        x, y, _, h = box_checked([spec["x"], spec["y"], 1, spec["height"]], im.size)
        floor = integer(spec["min_channel"], "min_channel")
        spread = integer(spec["max_channel_spread"], "max_channel_spread")
        run_min = integer(spec.get("min_run", 1), "min_run")
        if not 0 <= floor <= 255 or not 0 <= spread <= 255 or run_min < 1:
            raise ValueError("invalid vertical_scans threshold")
        runs = []
        start = None
        for yy in range(y, y + h + 1):
            p = im.getpixel((x, yy)) if yy < y + h else None
            match = (
                p is not None
                and p[3] == 255
                and min(p[:3]) >= floor
                and max(p[:3]) - min(p[:3]) <= spread
            )
            if match and start is None:
                start = yy
            if not match and start is not None:
                if yy - start >= run_min:
                    runs.append({"y_start": start, "y_end_exclusive": yy, "height": yy - start})
                start = None
        scans.append({"name": name, "configuration": spec, "runs": runs})

    if not regions and not scans:
        raise ValueError("provide at least one region (--color/--box/--extract) or vertical_scans entry")

    result: dict = {
        "source": str(source),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "source_size": list(im.size),
        "css_mapping": {
            "assumed_viewport_width": css_width,
            "css_per_image_pixel": factor,
        },
        "regions": regions,
        "groups": groups,
        "vertical_scans": scans,
    }
    if manifest_bytes is not None:
        result["input_manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()

    if out is not None:
        out.mkdir(parents=True, exist_ok=allow_existing_out)
        (out / "measurements.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        encoded = base64.b64encode(encode_png_bytes(im)).decode("ascii")
        svg = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{im.width}" height="{im.height}" viewBox="0 0 {im.width} {im.height}">',
            f'<image width="{im.width}" height="{im.height}" href="data:image/png;base64,{encoded}"/>',
        ]
        for region in regions:
            rx, ry, rw, rh = region["box"]
            label = html.escape(region["name"])
            color = "#36edcc" if region["kind"] == "box" else ("#ff7a45" if region["kind"] == "extract" else "#f6cb46")
            svg.append(
                f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" fill="none" stroke="{color}" stroke-width="2"/>'
                f'<text x="{rx + 3}" y="{ry + 15}" fill="{color}" stroke="#000" stroke-width="3" paint-order="stroke" font-size="13" font-family="sans-serif">{label}</text>'
            )
        svg.append("</svg>")
        (out / "annotations.svg").write_text("\n".join(svg), encoding="utf-8")

    for file_path, png_bytes in extracted_files:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(png_bytes)

    return result


def parse_spec(spec: str, kind: str, extra: dict | None = None) -> dict:
    if "=" not in spec:
        raise ValueError(f"--{kind} expects NAME=X,Y,W,H, got: {spec}")
    name, coords = spec.split("=", 1)
    parts = [p.strip() for p in coords.split(",")]
    if len(parts) != 4:
        raise ValueError(f"--{kind} coordinates must be 4 integers X,Y,W,H, got: {coords}")
    item: dict = {"name": name.strip(), "kind": kind, "box": [int(p) for p in parts]}
    if extra:
        item.update(extra)
    return item


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sample reference image palette medians, normalized proportions, and cropped PNG regions."
    )
    parser.add_argument("image", nargs="?", type=Path, help="Reference image path for direct CLI sampling.")
    parser.add_argument("--manifest", type=Path, help="JSON manifest path for batch measurement.")
    parser.add_argument("--out-dir", type=Path, help="Output directory (required with --manifest; optional otherwise).")
    parser.add_argument("--color", action="append", default=[], metavar="NAME=X,Y,W,H", help="Sample median hex color.")
    parser.add_argument("--box", action="append", default=[], metavar="NAME=X,Y,W,H", help="Measure pixel & normalized box.")
    parser.add_argument("--extract", action="append", default=[], metavar="NAME=X,Y,W,H", help="Crop region to PNG.")
    parser.add_argument("--css-width", type=float, help="Target CSS viewport width (e.g. 1440) for proportional mapping.")
    parser.add_argument("--white-to-alpha", action="store_true", help="Convert near-white background to alpha on --extract.")
    parser.add_argument("--key-color", help="Chroma-key hex color (e.g. #00FF00) to convert to alpha on --extract.")
    parser.add_argument("--despill", action="store_true", help="Suppress green spill along chroma-keyed edges.")
    args = parser.parse_args(argv)

    try:
        if args.manifest:
            if not args.out_dir:
                raise ValueError("--out-dir is required when --manifest is used")
            raw = args.manifest.read_bytes()
            data = json.loads(raw.decode("utf-8"))
            result = measure_data(
                data,
                base_dir=args.manifest.parent,
                out=args.out_dir,
                manifest_bytes=raw,
                allow_existing_out=False,
            )
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "regions": len(result["regions"]),
                        "groups": len(result["groups"]),
                        "output": str(args.out_dir),
                    }
                )
            )
            return 0

        if not args.image:
            parser.print_help()
            return 2

        extra_extract = {
            "white_to_alpha": args.white_to_alpha,
            "key_color": args.key_color,
            "despill": args.despill,
        }
        regions = (
            [parse_spec(s, "color") for s in args.color]
            + [parse_spec(s, "box") for s in args.box]
            + [parse_spec(s, "extract", extra_extract) for s in args.extract]
        )
        payload: dict = {"reference": str(args.image.resolve()), "regions": regions}
        if args.css_width is not None:
            payload["css_viewport_width"] = args.css_width
        result = measure_data(payload, base_dir=Path.cwd(), out=args.out_dir, allow_existing_out=True)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as err:
        sys.stderr.write(f"measure_reference error: {err}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
