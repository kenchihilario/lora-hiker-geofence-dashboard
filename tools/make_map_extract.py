#!/usr/bin/env python3
"""Prepare a small offline OpenStreetMap vector backdrop for Trailwatch.

Online mode makes one Overpass request (with at most one retry). Offline mode
accepts an OSM XML or GeoJSON export supplied by the operator.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

OVERPASS_ENDPOINT = "https://overpass-api.de/api/interpreter"
USER_AGENT = "Trailwatch-thesis-dashboard vector map extract (offline editor backdrop)"
MAX_BBOX_SIDE_M = 1000.0
MAX_GEOJSON_BYTES = 300 * 1024
HIGHWAYS = {"footway", "path", "pedestrian", "steps", "service", "residential", "tertiary", "secondary", "primary", "unclassified"}
KINDS = ("building", "path", "road", "water", "pitch", "track", "park")


def default_bbox(root: Path) -> tuple[float, float, float, float]:
    points: list[tuple[float, float]] = []
    pup_center = (14.5980, 121.0115)
    for path in sorted((root / "data" / "gpx").glob("*.gpx")):
        try:
            tree = ET.parse(path)
        except (ET.ParseError, OSError):
            continue
        track_points = []
        for point in tree.findall(".//{*}trkpt"):
            try:
                track_points.append((float(point.attrib["lat"]), float(point.attrib["lon"])))
            except (KeyError, ValueError):
                continue
        if not track_points:
            continue
        center = (sum(p[0] for p in track_points) / len(track_points), sum(p[1] for p in track_points) / len(track_points))
        # The data folder also contains Balagbag; the default is the PUP oval cluster only.
        if math.hypot((center[0] - pup_center[0]) * 111_320, (center[1] - pup_center[1]) * 111_320 * math.cos(math.radians(pup_center[0]))) <= 2_000:
            points.extend(track_points)
    if not points:
        raise ValueError("no raw GPX tracks found under data/gpx for the default PUP bbox")
    lat_min, lat_max = min(p[0] for p in points), max(p[0] for p in points)
    lon_min, lon_max = min(p[1] for p in points), max(p[1] for p in points)
    mid_lat = math.radians((lat_min + lat_max) / 2)
    pad_lat = 40 / 111_320
    pad_lon = 40 / (111_320 * math.cos(mid_lat))
    return lat_min - pad_lat, lon_min - pad_lon, lat_max + pad_lat, lon_max + pad_lon


def gpx_bbox(path: Path, pad_m: float = 150.0) -> tuple[float, float, float, float]:
    if not math.isfinite(pad_m) or pad_m < 0:
        raise ValueError("GPX padding must be a finite non-negative number of meters")
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as error:
        raise ValueError(f"could not read GPX track: {error}") from error
    points: list[tuple[float, float]] = []
    for point in tree.findall(".//{*}trkpt"):
        try:
            lat, lon = float(point.attrib["lat"]), float(point.attrib["lon"])
        except (KeyError, ValueError):
            continue
        if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            points.append((lat, lon))
    if not points:
        raise ValueError("GPX track contains no valid track points")
    lat_min, lat_max = min(p[0] for p in points), max(p[0] for p in points)
    lon_min, lon_max = min(p[1] for p in points), max(p[1] for p in points)
    mid_lat = math.radians((lat_min + lat_max) / 2)
    cos_lat = math.cos(mid_lat)
    if cos_lat <= 0:
        raise ValueError("GPX longitude padding is undefined at this latitude")
    pad_lat = pad_m / 111_320
    pad_lon = pad_m / (111_320 * cos_lat)
    bbox = (lat_min - pad_lat, lon_min - pad_lon, lat_max + pad_lat, lon_max + pad_lon)
    validate_bbox(bbox)
    return bbox


def bbox_size_m(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    south, west, north, east = bbox
    mid_lat = math.radians((south + north) / 2)
    height = (north - south) * 111_320
    width = (east - west) * 111_320 * math.cos(mid_lat)
    return width, height


def validate_bbox(bbox: tuple[float, float, float, float]) -> None:
    south, west, north, east = bbox
    if not all(math.isfinite(v) for v in bbox) or not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError("bbox must be south,west,north,east with valid increasing coordinates")
    width, height = bbox_size_m(bbox)
    if width > MAX_BBOX_SIDE_M or height > MAX_BBOX_SIDE_M:
        raise ValueError(f"bbox too large ({width:.1f} m x {height:.1f} m); each side must be at most 1000 m")


def overpass_query(bbox: tuple[float, float, float, float]) -> str:
    south, west, north, east = bbox
    box = f"({south:.8f},{west:.8f},{north:.8f},{east:.8f})"
    highway = "|".join(sorted(HIGHWAYS))
    selectors = [
        f'way["building"]{box};', f'relation["building"]{box};',
        f'way["highway"~"^({highway})$"]{box};', f'relation["highway"~"^({highway})$"]{box};',
        f'way["leisure"~"^(pitch|track|park|garden)$"]{box};', f'relation["leisure"~"^(pitch|track|park|garden)$"]{box};',
        f'way["landuse"]{box};', f'relation["landuse"]{box};',
        f'way["natural"="water"]{box};', f'relation["natural"="water"]{box};',
        f'way["waterway"]{box};', f'relation["waterway"]{box};',
    ]
    return "[out:json][timeout:60];\n(\n" + "\n".join(selectors) + "\n);\nout body geom;"


def request_overpass(bbox: tuple[float, float, float, float]) -> dict:
    body = urllib.parse.urlencode({"data": overpass_query(bbox)}).encode("utf-8")
    request = urllib.request.Request(OVERPASS_ENDPOINT, data=body, headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"})
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            last_error = error
            if attempt == 0:
                time.sleep(1)
    raise RuntimeError(f"Overpass request failed after one retry: {last_error}")


def tag_kind(tags: dict) -> str | None:
    if tags.get("building") not in (None, "no", "false"):
        return "building"
    highway = tags.get("highway")
    if highway in HIGHWAYS:
        return "path" if highway in {"footway", "path", "pedestrian", "steps"} else "road"
    leisure = tags.get("leisure")
    if leisure == "pitch":
        return "pitch"
    if leisure == "track":
        return "track"
    if tags.get("natural") == "water" or tags.get("waterway"):
        return "water"
    if leisure in {"park", "garden"} or tags.get("landuse"):
        return "park"
    return None


def coordinate_key(point: list[float]) -> tuple[float, float]:
    return round(float(point[0]), 7), round(float(point[1]), 7)


def join_relation_rings(members: list[dict], role: str) -> list[list[list[float]]]:
    segments = [m.get("geometry") for m in members if m.get("role", "outer") == role and len(m.get("geometry") or []) >= 2]
    chains: list[list[list[float]]] = []
    while segments:
        chain = [segments.pop(0)]
        changed = True
        while changed and coordinate_key(chain[-1][-1]) != coordinate_key(chain[0][0]):
            changed = False
            for index, segment in enumerate(segments):
                if coordinate_key(chain[-1][-1]) == coordinate_key(segment[0]):
                    chain.append(segment); segments.pop(index); changed = True; break
                if coordinate_key(chain[-1][-1]) == coordinate_key(segment[-1]):
                    chain.append(list(reversed(segment))); segments.pop(index); changed = True; break
                if coordinate_key(chain[0][0]) == coordinate_key(segment[-1]):
                    chain.insert(0, segment); segments.pop(index); changed = True; break
                if coordinate_key(chain[0][0]) == coordinate_key(segment[0]):
                    chain.insert(0, list(reversed(segment))); segments.pop(index); changed = True; break
        joined = [point for segment in chain for point in segment[:-1]] + chain[-1][-1:]
        if len(joined) >= 4 and coordinate_key(joined[0]) == coordinate_key(joined[-1]):
            chains.append(joined)
    return chains


def polygon_kind(tags: dict) -> bool:
    return bool(tags.get("building") not in (None, "no", "false") or tags.get("landuse") or tags.get("natural") == "water" or tags.get("leisure") in {"pitch", "track", "park", "garden"})


def make_geometry(tags: dict, lines: list[list[list[float]]], relation: bool = False):
    lines = [[list(map(float, point[:2])) for point in line] for line in lines if len(line) >= 2]
    if not lines:
        return None
    if polygon_kind(tags):
        if relation:
            rings = [ring for ring in lines if len(ring) >= 4 and coordinate_key(ring[0]) == coordinate_key(ring[-1])]
            if rings:
                return {"type": "MultiPolygon", "coordinates": [[ring] for ring in rings]}
        else:
            ring = lines[0]
            if len(ring) >= 4 and coordinate_key(ring[0]) == coordinate_key(ring[-1]):
                return {"type": "Polygon", "coordinates": [ring]}
    if len(lines) == 1:
        return {"type": "LineString", "coordinates": lines[0]}
    return {"type": "MultiLineString", "coordinates": lines}


def osm_json_features(data: dict) -> list[dict]:
    features = []
    for element in data.get("elements", []):
        tags = element.get("tags") or {}
        kind = tag_kind(tags)
        if kind is None:
            continue
        if element.get("type") == "way":
            geometry = [[(p["lon"], p["lat"]) for p in element.get("geometry", [])]]
            geom = make_geometry(tags, geometry)
        elif element.get("type") == "relation":
            members = element.get("members", [])
            lines = [[(p["lon"], p["lat"]) for p in member.get("geometry", [])] for member in members if member.get("type") == "way"]
            geom = make_geometry(tags, lines, relation=True)
        else:
            continue
        if geom:
            features.append(candidate_feature(geom, kind, tags))
    return deduplicate(features)


def osm_xml_features(path: Path) -> list[dict]:
    root = ET.parse(path).getroot()
    nodes = {node.attrib["id"]: (float(node.attrib["lon"]), float(node.attrib["lat"])) for node in root.findall("node")}
    ways = {way.attrib["id"]: way for way in root.findall("way")}
    features = []
    relation_way_ids: set[str] = set()
    for relation in root.findall("relation"):
        tags = {tag.attrib["k"]: tag.attrib["v"] for tag in relation.findall("tag")}
        kind = tag_kind(tags)
        if kind is None:
            continue
        members = []
        for member in relation.findall("member"):
            if member.attrib.get("type") != "way" or member.attrib.get("ref") not in ways:
                continue
            way_id = member.attrib["ref"]
            relation_way_ids.add(way_id)
            line = [nodes[nd.attrib["ref"]] for nd in ways[way_id].findall("nd") if nd.attrib["ref"] in nodes]
            members.append({"role": member.attrib.get("role", "outer"), "geometry": line})
        if polygon_kind(tags):
            outer = join_relation_rings(members, "outer")
            geom = make_geometry(tags, outer, relation=True)
        else:
            geom = make_geometry(tags, [m["geometry"] for m in members])
        if geom:
            features.append(candidate_feature(geom, kind, tags, osm_id=f"relation/{relation.attrib['id']}"))
    for way in ways.values():
        tags = {tag.attrib["k"]: tag.attrib["v"] for tag in way.findall("tag")}
        kind = tag_kind(tags)
        if kind is None or way.attrib["id"] in relation_way_ids:
            continue
        line = [nodes[nd.attrib["ref"]] for nd in way.findall("nd") if nd.attrib["ref"] in nodes]
        geom = make_geometry(tags, [line])
        if geom:
            features.append(candidate_feature(geom, kind, tags, osm_id=f"way/{way.attrib['id']}"))
    return deduplicate(features)


def geojson_features(data: dict) -> list[dict]:
    features = []
    for feature in data.get("features", []) if data.get("type") == "FeatureCollection" else []:
        properties = feature.get("properties") or {}
        tags = properties.get("tags") if isinstance(properties.get("tags"), dict) else properties
        kind = properties.get("kind") or tag_kind(tags)
        if kind not in KINDS:
            continue
        geometry = feature.get("geometry")
        if geometry and geometry.get("type") in {"Polygon", "MultiPolygon", "LineString", "MultiLineString"}:
            features.append(candidate_feature(geometry, kind, tags, osm_id=properties.get("@id") or properties.get("id")))
    return deduplicate(features)


def candidate_feature(geometry: dict, kind: str, tags: dict, osm_id: str | None = None) -> dict:
    return {"feature": {"type": "Feature", "properties": {"kind": kind}, "geometry": round_geometry(geometry)}, "osm_id": osm_id, "name": tags.get("name"), "highway": tags.get("highway"), "rank": geometry_size(geometry)}


def round_geometry(geometry: dict) -> dict:
    def visit(value):
        if isinstance(value, (list, tuple)) and len(value) >= 2 and all(isinstance(n, (int, float)) for n in value[:2]):
            return [round(float(n), 7) for n in value if isinstance(n, (int, float))]
        if isinstance(value, list):
            return [visit(item) for item in value]
        return value
    return {"type": geometry["type"], "coordinates": visit(geometry["coordinates"])}


def geometry_points(geometry: dict) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    def walk(value):
        if isinstance(value, list) and len(value) >= 2 and all(isinstance(n, (int, float)) for n in value[:2]):
            points.append((float(value[0]), float(value[1])))
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(geometry.get("coordinates", []))
    return points


def geometry_size(geometry: dict) -> float:
    pts = geometry_points(geometry)
    if len(pts) < 2:
        return 0
    lat0 = math.radians(sum(p[1] for p in pts) / len(pts))
    xy = [(lon * math.cos(lat0), lat) for lon, lat in pts]
    return abs(sum(xy[i][0] * xy[(i + 1) % len(xy)][1] - xy[(i + 1) % len(xy)][0] * xy[i][1] for i in range(len(xy)))) / 2 if geometry["type"] in {"Polygon", "MultiPolygon"} else sum(math.dist(xy[i], xy[i + 1]) for i in range(len(xy) - 1))


def deduplicate(features: list[dict]) -> list[dict]:
    seen = set()
    output = []
    for item in features:
        key = item.get("osm_id") or json.dumps(item["feature"], sort_keys=True, separators=(",", ":"))
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
    return output


def geojson_bytes(candidates: list[dict]) -> bytes:
    data = {"type": "FeatureCollection", "features": [item["feature"] for item in candidates]}
    return (json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def trim_to_limit(candidates: list[dict]) -> tuple[list[dict], list[str]]:
    data = list(candidates)
    dropped = []
    categories = [
        sorted((x for x in data if x["feature"]["properties"]["kind"] == "building"), key=lambda x: x["rank"]),
        sorted((x for x in data if x["feature"]["properties"]["kind"] == "road" and x.get("highway") == "service" and not x.get("name")), key=lambda x: x["rank"]),
    ]
    for category in categories:
        for item in category:
            if len(geojson_bytes(data)) <= MAX_GEOJSON_BYTES:
                break
            data.remove(item)
            dropped.append(item.get("osm_id") or item["feature"]["properties"]["kind"])
        if len(geojson_bytes(data)) <= MAX_GEOJSON_BYTES:
            break
    return data, dropped


def load_input(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".osm":
        return osm_xml_features(path)
    if suffix in {".json", ".geojson"}:
        return geojson_features(json.loads(path.read_text(encoding="utf-8")))
    raise ValueError("input must be an .osm, .json, or .geojson file")


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-id", default="pup")
    parser.add_argument("--bbox", nargs=4, type=float, metavar=("SOUTH", "WEST", "NORTH", "EAST"))
    parser.add_argument("--gpx", type=Path, help="compute the extract bounds from this GPX track")
    parser.add_argument("--pad-m", type=float, default=150.0, help="padding around --gpx bounds in meters (default: 150)")
    parser.add_argument("--input", type=Path, help="manual .osm or .geojson export; skips the Overpass request")
    parser.add_argument("--out", type=Path, default=Path("public/assets/maps"))
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9_-]+", args.site_id):
        parser.error("site id may contain lowercase letters, digits, underscore, and hyphen only")
    if args.gpx and args.bbox:
        parser.error("--gpx and --bbox cannot be used together")
    try:
        if args.gpx:
            gpx_path = args.gpx if args.gpx.is_absolute() else root / args.gpx
            bbox = gpx_bbox(gpx_path, args.pad_m)
        else:
            bbox = tuple(args.bbox) if args.bbox else default_bbox(root)
            validate_bbox(bbox)
    except ValueError as error:
        parser.error(str(error))
    print(f"Extract bbox south,west,north,east: {','.join(f'{v:.8f}' for v in bbox)}")
    try:
        if args.input:
            candidates = load_input(args.input)
            source_date = datetime.now(timezone.utc).date().isoformat()
            source = "OpenStreetMap contributors, ODbL"
        else:
            candidates = osm_json_features(request_overpass(bbox))
            source_date = datetime.now(timezone.utc).date().isoformat()
            source = "OpenStreetMap contributors, ODbL"
    except Exception as error:
        if args.input:
            print(f"Could not read local extract: {error}", file=sys.stderr)
            return 2
        print(f"Overpass is unavailable: {error}", file=sys.stderr)
        command = f"python tools/make_map_extract.py --site-id {args.site_id} --input tmp/{args.site_id}.osm --bbox {','.join(f'{v:.8f}' for v in bbox)} --out public/assets/maps"
        print("Export this same small bbox from openstreetmap.org using Export > Manually select a different area, save it as tmp/" + args.site_id + ".osm, then run:")
        print(command)
        return 2

    if not candidates:
        print("The extract contained no supported map features; no files were written.", file=sys.stderr)
        return 2
    output_dir = args.out if args.out.is_absolute() else root / args.out
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates, dropped = trim_to_limit(candidates)
    content = geojson_bytes(candidates)
    if len(content) > MAX_GEOJSON_BYTES:
        print(f"GeoJSON remains over 300 KB ({len(content)} bytes) after dropping eligible small buildings and unnamed service roads.", file=sys.stderr)
        return 2
    geojson_path = output_dir / f"{args.site_id}.geojson"
    metadata_path = output_dir / f"{args.site_id}.json"
    counts = {kind: sum(x["feature"]["properties"]["kind"] == kind for x in candidates) for kind in KINDS}
    metadata = {"bounds": {"north": bbox[2], "south": bbox[0], "east": bbox[3], "west": bbox[1]}, "source": source, "extraction_date": source_date, "feature_counts": counts}
    geojson_path.write_bytes(content)
    metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {geojson_path} ({len(content)} bytes)")
    print(f"Saved {metadata_path}")
    print("Feature counts: " + json.dumps(counts, sort_keys=True))
    if dropped:
        print(f"Dropped {len(dropped)} features to stay under 300 KB: " + ", ".join(map(str, dropped)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
