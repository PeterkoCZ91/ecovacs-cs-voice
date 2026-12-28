#!/usr/bin/env python3
"""Render a decoded /app/dln/api/device/map/all JSON file (from ecortc_diag.py --dump-map)
into a clean standalone SVG floorplan (walls, rooms, carpets, and furniture).

Pure Python stdlib — no matplotlib, Pillow, or external packages required.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import lzma
import struct
from typing import Any

ROOM_PALETTE = [
    "#1e3a5f",
    "#254b4e",
    "#3d3556",
    "#4a3b2c",
    "#2b4738",
    "#4c2e3c",
]


def _parse_outline_polygons(outline_data: Any) -> list[list[tuple[float, float]]]:
    """Parse onMapInfo_V2 decoded outline into polyline/polygon point lists (mm)."""
    polys: list[list[tuple[float, float]]] = []
    if not isinstance(outline_data, list):
        return polys
    for room_group in outline_data:
        if not isinstance(room_group, list):
            continue
        for seg in room_group:
            if not isinstance(seg, str):
                continue
            pts: list[tuple[float, float]] = []
            parts = seg.split(";")
            for part in parts:
                coords = part.split(",")
                if len(coords) < 2:
                    continue
                try:
                    pts.append((float(coords[0]), float(coords[1])))
                except ValueError:
                    continue
            if len(pts) >= 2:
                polys.append(pts)
    return polys


def _parse_furniture_polygons(furniture: Any) -> list[tuple[int, list[tuple[float, float]]]]:
    out: list[tuple[int, list[tuple[float, float]]]] = []
    info = (furniture or {}).get("info") if isinstance(furniture, dict) else None
    if not isinstance(info, list):
        return out
    for item in info:
        if not isinstance(item, dict):
            continue
        content = item.get("content") or ""
        ftype = int(item.get("type") or 0)
        pts: list[tuple[float, float]] = []
        for token in str(content).split(";"):
            coords = token.split(",")
            if len(coords) >= 2:
                try:
                    pts.append((float(coords[0]), float(coords[1])))
                except ValueError:
                    continue
        if len(pts) >= 3:
            out.append((ftype, pts))
    return out


def _parse_carpets(map_sets: dict[str, Any]) -> list[list[tuple[float, float]]]:
    out: list[list[tuple[float, float]]] = []
    ct = map_sets.get("ct")
    if not isinstance(ct, list):
        return out
    for entry in ct:
        if not isinstance(entry, list) or len(entry) < 11:
            continue
        pts: list[tuple[float, float]] = []
        nums = entry[3:]
        for i in range(0, len(nums) - 1, 2):
            try:
                pts.append((float(nums[i]), float(nums[i + 1])))
            except ValueError:
                break
        if len(pts) >= 3:
            out.append(pts)
    return out


def _parse_rooms(map_sets: dict[str, Any]) -> list[dict[str, Any]]:
    rooms: list[dict[str, Any]] = []
    ar = map_sets.get("ar")
    if not isinstance(ar, list):
        return rooms
    for entry in ar:
        if not isinstance(entry, list) or len(entry) < 7:
            continue
        try:
            rooms.append(
                {
                    "id": str(entry[0]),
                    "name": str(entry[1]),
                    "x": float(entry[5]),
                    "y": float(entry[6]),
                }
            )
        except ValueError:
            continue
    return rooms


def decode_map_trace(trace_value: str) -> list[tuple[float, float, int]]:
    """Decode Ecovacs base64-LZMA mapTrace.traceValue into [(x_mm, y_mm, flag), ...].

    Format: 5-byte LZMA props + 4-byte LE size + stream (padded to 8-byte size for
    standard LZMA_ALONE), unpacking to 5-byte <hhB records (x/y in cm -> *10 mm).
    """
    raw = base64.b64decode(trace_value)
    if len(raw) < 9:
        return []
    dec = lzma.decompress(raw[:9] + b"\x00\x00\x00\x00" + raw[9:], format=lzma.FORMAT_ALONE)
    pts: list[tuple[float, float, int]] = []
    for i in range(0, len(dec) - 4, 5):
        x_cm, y_cm, flag = struct.unpack_from("<hhB", dec, i)
        pts.append((float(x_cm * 10), float(y_cm * 10), flag))
    return pts


def render_svg(
    decoded_map: dict[str, Any],
    padding_mm: float = 450.0,
    width_px: int = 900,
    trace_pts: list[tuple[float, float, int]] | None = None,
    dock_pos: tuple[float, float] | None = None,
) -> str:
    map_sets = decoded_map.get("map_sets") or {}
    outline_data = (decoded_map.get("outline") or {}).get("data")
    walls = _parse_outline_polygons(outline_data)
    carpets = _parse_carpets(map_sets)
    furniture = _parse_furniture_polygons(decoded_map.get("furniture"))
    rooms = _parse_rooms(map_sets)

    all_pts: list[tuple[float, float]] = []
    for poly in walls:
        all_pts.extend(poly)
    for poly in carpets:
        all_pts.extend(poly)
    for _, poly in furniture:
        all_pts.extend(poly)
    for r in rooms:
        all_pts.append((r["x"], r["y"]))
    if trace_pts:
        all_pts.extend((p[0], p[1]) for p in trace_pts)
    if dock_pos is not None:
        all_pts.append(dock_pos)

    if not all_pts:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200" width="400" height="200">'
            '<rect width="100%" height="100%" fill="#0f172a"/>'
            '<text x="200" y="105" text-anchor="middle" fill="#94a3b8" font-family="sans-serif" font-size="16">'
            "No map geometry available</text></svg>\n"
        )

    xs = [p[0] for p in all_pts]
    ys = [-p[1] for p in all_pts]  # flip Y so north is up
    min_x, max_x = min(xs) - padding_mm, max(xs) + padding_mm
    min_y, max_y = min(ys) - padding_mm, max(ys) + padding_mm
    vw = max(100.0, max_x - min_x)
    vh = max(100.0, max_y - min_y)
    height_px = max(200, int(round(width_px * (vh / vw))))
    stroke_wall = max(18.0, vw * 0.006)
    font_size = max(160.0, vw * 0.028)

    def fmt_pts(poly: list[tuple[float, float]]) -> str:
        return " ".join(f"{x:.1f},{-y:.1f}" for x, y in poly)

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{min_x:.1f} {min_y:.1f} {vw:.1f} {vh:.1f}" '
        f'width="{width_px}" height="{height_px}">',
        f'  <rect x="{min_x:.1f}" y="{min_y:.1f}" width="{vw:.1f}" height="{vh:.1f}" fill="#0f172a"/>',
    ]

    for idx, poly in enumerate(walls):
        fill = ROOM_PALETTE[idx % len(ROOM_PALETTE)]
        lines.append(
            f'  <polygon points="{fmt_pts(poly)}" fill="{fill}" fill-opacity="0.72" '
            f'stroke="#e2e8f0" stroke-width="{stroke_wall:.1f}" stroke-linejoin="round"/>'
        )

    for poly in carpets:
        lines.append(
            f'  <polygon points="{fmt_pts(poly)}" fill="#38bdf8" fill-opacity="0.22" '
            f'stroke="#38bdf8" stroke-width="{stroke_wall * 0.6:.1f}" stroke-dasharray="{stroke_wall * 2:.0f},{stroke_wall:.0f}"/>'
        )

    for ftype, poly in furniture:
        fill = "#f59e0b" if ftype == 8 else "#64748b"
        lines.append(
            f'  <polygon points="{fmt_pts(poly)}" fill="{fill}" fill-opacity="0.38" '
            f'stroke="{fill}" stroke-width="{stroke_wall * 0.5:.1f}" stroke-linejoin="round"/>'
        )

    if trace_pts and len(trace_pts) >= 2:
        tstr = " ".join(f"{x:.1f},{-y:.1f}" for x, y, _ in trace_pts)
        lines.append(
            f'  <polyline points="{tstr}" fill="none" stroke="#34d399" '
            f'stroke-width="{stroke_wall * 0.7:.1f}" stroke-linecap="round" stroke-linejoin="round" opacity="0.9"/>'
        )

    if dock_pos is not None:
        dx, dy = dock_pos[0], -dock_pos[1]
        lines.append(
            f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="{stroke_wall * 2.2:.1f}" '
            f'fill="#ef4444" stroke="#f8fafc" stroke-width="{stroke_wall * 0.5:.1f}"/>'
        )

    for r in rooms:
        rx, ry = r["x"], -r["y"]
        label = html.escape(r["name"])
        lines.append(
            f'  <text x="{rx:.1f}" y="{ry:.1f}" text-anchor="middle" dominant-baseline="middle" '
            f'fill="#f8fafc" stroke="#0f172a" stroke-width="{font_size * 0.14:.1f}" paint-order="stroke" '
            f'font-family="system-ui, sans-serif" font-size="{font_size:.1f}" font-weight="600">{label}</text>'
        )

    lines.append("</svg>\n")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Render decoded Ecovacs map JSON to SVG")
    ap.add_argument("input_json", help="JSON file produced by ecortc_diag.py --dump-map")
    ap.add_argument("output_svg", help="Output SVG path")
    ap.add_argument("--trace-value", default="", help="optional base64-LZMA mapTrace.traceValue to overlay")
    ap.add_argument("--width", type=int, default=900)
    args = ap.parse_args()

    with open(args.input_json, "r", encoding="utf-8") as fh:
        decoded_map = json.load(fh)
    tpts = decode_map_trace(args.trace_value) if args.trace_value else None
    svg = render_svg(decoded_map, width_px=args.width, trace_pts=tpts)
    with open(args.output_svg, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(f"Rendered {args.output_svg} ({len(svg)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
