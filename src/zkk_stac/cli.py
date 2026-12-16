"""Command-line interface: `stac-search search|collections|download`."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from pystac_client.exceptions import APIError

from . import core as s


def _bbox(text: str) -> list[float]:
    parts = text.replace(",", " ").split()
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("bbox needs 4 numbers: west,south,east,north")
    try:
        return [float(p) for p in parts]
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"bad bbox: {text}") from err


def _table(items: list[s.ItemSummary]) -> str:
    if not items:
        return "No items found."
    rows = [("ID", "DATE", "CLOUD %")]
    for it in items:
        cloud = f"{it.cloud_cover:.1f}" if it.cloud_cover is not None else "-"
        rows.append((it.id, (it.datetime or "-")[:19], cloud))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stac-search", description=__doc__)
    p.add_argument("--api", default=s.DEFAULT_API, help=f"STAC API URL (default: {s.DEFAULT_API})")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("search", help="search for items")
    sp.add_argument("--bbox", type=_bbox, help="west,south,east,north in degrees")
    sp.add_argument("--date", help='date or interval, e.g. "2026-11-01/2026-11-30"')
    sp.add_argument("-c", "--collection", action="append", help=f"collection id (default: {s.DEFAULT_COLLECTION}); repeatable")
    sp.add_argument("--max-cloud", type=float, help="maximum cloud cover, 0-100")
    sp.add_argument("-n", "--limit", type=int, default=10, help="maximum items (default 10)")
    sp.add_argument("-f", "--format", choices=["table", "json", "geojson"], default="table")

    sub.add_parser("collections", help="list collections")

    dp = sub.add_parser("download", help="download assets of one item")
    dp.add_argument("item_id")
    dp.add_argument("-c", "--collection", default=s.DEFAULT_COLLECTION)
    dp.add_argument("-a", "--asset", action="append", help="asset key (default: thumbnail); repeatable")
    dp.add_argument("-o", "--out", default="downloads", help="output directory (default: downloads)")
    sn = sub.add_parser("snapshot", help="save true-colour images of a small area around a point")
    sn.add_argument("lat", type=float, nargs="?", help="latitude, e.g. 52.59 (or use --zones)")
    sn.add_argument("lon", type=float, nargs="?", help="longitude, e.g. 41.50")
    sn.add_argument("--zones", help="JSON/GeoJSON file of zones: frame the image on them and draw their outlines")
    sn.add_argument("--match", help="with --zones: only zones whose name contains this text")
    sn.add_argument("--margin", type=float, default=0.5, help="with --zones: km of margin around them (default 0.5)")
    sn.add_argument("--size", type=float, default=2.0, help="side of the square in km (default 2)")
    sn.add_argument("--date", help='date interval (default: last 90 days), e.g. "2026-06-01/2026-08-31"')
    sn.add_argument("-n", "--count", type=int, default=3, help="how many clear images to save (default 3)")
    sn.add_argument("--max-local-cloud", type=float, default=10, help="max %% cloud over the area itself (default 10)")
    sn.add_argument("-o", "--out", default="snapshots", help="output directory (default: snapshots)")
    return p


def _snapshot(args) -> int:
    from datetime import date, timedelta

    zones = s.load_zones(args.zones, args.match) if args.zones else []
    if args.zones:
        if not zones:
            print(f"No zones match '{args.match}' in {args.zones}", file=sys.stderr)
            return 1
        print(f"{len(zones)} zones selected", file=sys.stderr)
        bbox = s.zones_bbox(zones, args.margin)
    elif args.lat is None or args.lon is None:
        print("error: give lat lon, or --zones FILE", file=sys.stderr)
        return 2
    else:
        bbox = s.bbox_around(args.lat, args.lon, args.size)
    when = args.date or f"{date.today() - timedelta(days=90)}/{date.today()}"
    items = s.search(bbox=bbox, datetime=when, collections=[s.DEFAULT_COLLECTION],
                     max_cloud=95, limit=200, api_url=args.api)
    print(f"{len(items)} captures in {when}; checking clouds over your area...", file=sys.stderr)
    saved = 0
    seen_days = set()
    for it in items:
        day = (it.datetime or "")[:10]
        if day in seen_days or "visual" not in it.assets:
            continue
        cloud = s.local_cloud_fraction(it.assets["scl"], bbox) if "scl" in it.assets else None
        pct = "?" if cloud is None else f"{cloud * 100:.0f}%"
        if cloud is not None and cloud * 100 > args.max_local_cloud:
            print(f"  {day}: skipped, {pct} cloud over the area", file=sys.stderr)
            continue
        path = s.crop_visual(it.assets["visual"], bbox, f"{args.out}/{day}_{it.id}.png",
                             outlines=zones, label=day)
        print(f"  {day}: saved {path} ({pct} cloud)")
        seen_days.add(day)
        saved += 1
        if saved >= args.count:
            break
    if not saved:
        print("No clear images in this period; try a longer --date range.", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "snapshot":
            return _snapshot(args)

        if args.command == "collections":
            for cid, title in s.list_collections(args.api):
                print(f"{cid}\t{title}")

        elif args.command == "search":
            collections = args.collection or [s.DEFAULT_COLLECTION]
            common = dict(bbox=args.bbox, datetime=args.date, collections=collections,
                          max_cloud=args.max_cloud, limit=args.limit, api_url=args.api)
            if args.format == "geojson":
                items = s.search(raw=True, **common)
                fc = {"type": "FeatureCollection", "features": [i.to_dict() for i in items]}
                print(json.dumps(fc, indent=2))
            else:
                items = s.search(**common)
                if args.format == "json":
                    print(json.dumps([i.to_dict() for i in items], indent=2))
                else:
                    print(_table(items))

        elif args.command == "download":
            found = s.search(ids=[args.item_id], collections=[args.collection], limit=1, api_url=args.api)
            if not found:
                print(f"Item {args.item_id} not found in {args.collection}", file=sys.stderr)
                return 1
            item = found[0]
            for key in args.asset or ["thumbnail"]:
                if key not in item.assets:
                    print(f"No asset '{key}'. Available: {', '.join(sorted(item.assets))}", file=sys.stderr)
                    return 1
                ext = item.assets[key].rsplit(".", 1)[-1].split("?")[0]
                path = s.download_asset(item.assets[key], args.out, f"{item.id}_{key}.{ext}")
                print(path)
    except (ValueError, APIError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
