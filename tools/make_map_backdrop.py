#!/usr/bin/env python3
"""Stitch a small local XYZ tile set into an offline safe-zone backdrop.

This tool never contacts a tile server. Populate --tiles-dir from a source whose
terms permit offline use; tiles are expected at <dir>/<z>/<x>/<y>.png.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys

MAX_TILES = 30
MAX_IMAGE_BYTES = int(1.5 * 1024 * 1024)
TILE_SIZE = 256


def tile_x(longitude: float, zoom: int) -> float:
    return (longitude + 180.0) / 360.0 * (2**zoom)


def tile_y(latitude: float, zoom: int) -> float:
    latitude = max(-85.0511287798066, min(85.0511287798066, latitude))
    radians = math.radians(latitude)
    return (1.0 - math.asinh(math.tan(radians)) / math.pi) / 2.0 * (2**zoom)


def latitude_at_tile_y(y: float, zoom: int) -> float:
    n = math.pi * (1.0 - 2.0 * y / (2**zoom))
    return math.degrees(math.atan(math.sinh(n)))


def longitude_at_tile_x(x: float, zoom: int) -> float:
    return x / (2**zoom) * 360.0 - 180.0


def calculate_plan(center_lat: float, center_lon: float, radius_m: float, zoom: int) -> dict:
    if not (-85.0511287798066 <= center_lat <= 85.0511287798066):
        raise ValueError("center latitude is outside the Web Mercator range")
    if not (-180 <= center_lon <= 180):
        raise ValueError("center longitude must be between -180 and 180")
    if radius_m <= 0:
        raise ValueError("radius must be positive")
    if not (0 <= zoom <= 22):
        raise ValueError("zoom must be from 0 to 22")

    # Convert the ground-radius bounding box to latitude/longitude. The
    # longitude span grows by sec(latitude); the meridian span does not.
    angular_radius = radius_m / 6378137.0
    lat_delta = math.degrees(angular_radius)
    lon_delta = math.degrees(radius_m / (6378137.0 * math.cos(math.radians(center_lat))))
    north = min(85.0511287798066, center_lat + lat_delta)
    south = max(-85.0511287798066, center_lat - lat_delta)
    west = max(-180.0, center_lon - lon_delta)
    east = min(180.0, center_lon + lon_delta)
    n = 2**zoom
    x_min = max(0, min(n - 1, math.floor(tile_x(west, zoom))))
    x_max = max(0, min(n - 1, math.floor(tile_x(east, zoom))))
    y_min = max(0, min(n - 1, math.floor(tile_y(north, zoom))))
    y_max = max(0, min(n - 1, math.floor(tile_y(south, zoom))))
    tiles = [{"z": zoom, "x": x, "y": y} for y in range(y_min, y_max + 1) for x in range(x_min, x_max + 1)]
    bounds = {
        "north": latitude_at_tile_y(y_min, zoom),
        "south": latitude_at_tile_y(y_max + 1, zoom),
        "west": longitude_at_tile_x(x_min, zoom),
        "east": longitude_at_tile_x(x_max + 1, zoom),
    }
    return {"zoom": zoom, "tiles": tiles, "tile_count": len(tiles), "bounds": bounds}


def encode_png(image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-id", default="pup")
    parser.add_argument("--center-lat", type=float, default=14.5980)
    parser.add_argument("--center-lon", type=float, default=121.0115)
    parser.add_argument("--radius-m", type=float, default=350)
    parser.add_argument("--zoom", type=int, default=18)
    parser.add_argument("--tiles-dir", type=Path, default=Path("tmp/tiles"))
    parser.add_argument("--fetch-date", help="optional source-tile acquisition date (ISO 8601); left unknown otherwise")
    parser.add_argument("--plan-only", action="store_true", help="print the offline tile plan without reading images")
    parser.add_argument("--tile-bounds", nargs=3, type=int, metavar=("ZOOM", "X", "Y"), help="print geographic bounds for one XYZ tile")
    args = parser.parse_args()
    if args.tile_bounds:
        z, x, y = args.tile_bounds
        if not (0 <= z <= 22 and 0 <= x < 2**z and 0 <= y < 2**z):
            parser.error("tile coordinates are outside the selected zoom range")
        print(json.dumps({"north": latitude_at_tile_y(y, z), "south": latitude_at_tile_y(y + 1, z), "west": longitude_at_tile_x(x, z), "east": longitude_at_tile_x(x + 1, z)}, indent=2))
        return 0
    if not re.fullmatch(r"[a-z0-9_-]+", args.site_id):
        parser.error("site id may contain lowercase letters, digits, underscore, and hyphen only")
    try:
        plan = calculate_plan(args.center_lat, args.center_lon, args.radius_m, args.zoom)
    except ValueError as error:
        parser.error(str(error))
    print(f"Tile count: {plan['tile_count']}")
    if plan["tile_count"] > MAX_TILES:
        print(f"Refusing: the area needs more than {MAX_TILES} tiles; lower the radius or zoom.", file=sys.stderr)
        return 2
    if args.plan_only:
        print(json.dumps(plan, indent=2))
        return 0

    try:
        from PIL import Image
    except ImportError:
        print("Pillow is required to stitch local tiles; install it with: python -m pip install Pillow", file=sys.stderr)
        return 2

    root = Path(__file__).resolve().parents[1]
    tiles_dir = args.tiles_dir if args.tiles_dir.is_absolute() else root / args.tiles_dir
    paths = [(tile, tiles_dir / str(tile["z"]) / str(tile["x"]) / f"{tile['y']}.png") for tile in plan["tiles"]]
    missing = [str(path) for _, path in paths if not path.is_file()]
    if missing:
        print("Missing local XYZ tiles (no network requests are made):", file=sys.stderr)
        print("\n".join(f"  {item}" for item in missing), file=sys.stderr)
        print("Populate the local tile cache from an offline-permitted source, then rerun.", file=sys.stderr)
        return 2
    images = []
    for tile, path in paths:
        with Image.open(path) as source:
            image = source.convert("RGBA")
            if image.size != (TILE_SIZE, TILE_SIZE):
                print(f"Expected a 256x256 PNG tile: {path}", file=sys.stderr)
                return 2
            images.append((tile, image.copy()))
    x0 = min(tile["x"] for tile in plan["tiles"])
    y0 = min(tile["y"] for tile in plan["tiles"])
    x1 = max(tile["x"] for tile in plan["tiles"])
    y1 = max(tile["y"] for tile in plan["tiles"])
    mosaic = Image.new("RGBA", ((x1 - x0 + 1) * TILE_SIZE, (y1 - y0 + 1) * TILE_SIZE))
    for tile, image in images:
        mosaic.paste(image, ((tile["x"] - x0) * TILE_SIZE, (tile["y"] - y0) * TILE_SIZE))

    encoded = encode_png(mosaic)
    if len(encoded) > MAX_IMAGE_BYTES:
        ratio = math.sqrt(MAX_IMAGE_BYTES / len(encoded)) * 0.96
        while len(encoded) > MAX_IMAGE_BYTES:
            size = (max(1, int(mosaic.width * ratio)), max(1, int(mosaic.height * ratio)))
            reduced = mosaic.resize(size, Image.Resampling.LANCZOS)
            encoded = encode_png(reduced)
            ratio *= 0.9

    maps_dir = root / "public" / "assets" / "maps"
    maps_dir.mkdir(parents=True, exist_ok=True)
    image_path = maps_dir / f"{args.site_id}.png"
    metadata_path = maps_dir / f"{args.site_id}.json"
    image_path.write_bytes(encoded)
    metadata = {
        "bounds": plan["bounds"],
        "zoom": plan["zoom"],
        "tiles": plan["tiles"],
        "fetch_date": args.fetch_date,
        "prepared_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "attribution": "© OpenStreetMap contributors",
        "image": image_path.name,
    }
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {image_path} ({len(encoded)} bytes, {mosaic.width}x{mosaic.height} source pixels)")
    print(f"Saved {metadata_path}")
    print(json.dumps(metadata["bounds"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
