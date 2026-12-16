"""Thin, testable wrappers around pystac-client."""

from __future__ import annotations

import shutil
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from pystac_client import Client

DEFAULT_API = "https://earth-search.aws.element84.com/v1"
DEFAULT_COLLECTION = "sentinel-2-l2a"


@dataclass
class ItemSummary:
    """The fields of a STAC item most people care about."""

    id: str
    collection: str | None
    datetime: str | None
    cloud_cover: float | None
    bbox: list[float] | None
    assets: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_item(cls, item: Any) -> "ItemSummary":
        dt = item.datetime.isoformat() if item.datetime else item.properties.get("datetime")
        return cls(
            id=item.id,
            collection=item.collection_id,
            datetime=dt,
            cloud_cover=item.properties.get("eo:cloud_cover"),
            bbox=list(item.bbox) if item.bbox else None,
            assets={key: asset.href for key, asset in item.assets.items()},
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def open_client(api_url: str = DEFAULT_API) -> Client:
    return Client.open(api_url)


def search(
    bbox: Sequence[float] | None = None,
    datetime: str | None = None,
    collections: Sequence[str] = (DEFAULT_COLLECTION,),
    max_cloud: float | None = None,
    limit: int = 10,
    ids: Sequence[str] | None = None,
    api_url: str = DEFAULT_API,
    client: Client | None = None,
    raw: bool = False,
) -> list[Any]:
    """Search a STAC API and return ItemSummary objects (or pystac Items if raw=True).

    bbox is [west, south, east, north] in degrees; datetime is a single
    date/time or an interval such as "2026-11-01/2026-11-30".
    """
    if bbox is not None and len(bbox) != 4:
        raise ValueError("bbox must have 4 numbers: west south east north")
    if max_cloud is not None and not 0 <= max_cloud <= 100:
        raise ValueError("max_cloud must be between 0 and 100")

    client = client or open_client(api_url)
    query = {"eo:cloud_cover": {"lte": max_cloud}} if max_cloud is not None else None
    results = client.search(
        collections=list(collections) if collections else None,
        bbox=list(bbox) if bbox is not None else None,
        datetime=datetime,
        ids=list(ids) if ids else None,
        query=query,
        sortby=[{"field": "properties.datetime", "direction": "desc"}],
        max_items=limit,
    )
    items = list(results.items())
    return items if raw else [ItemSummary.from_item(i) for i in items]


def list_collections(api_url: str = DEFAULT_API, client: Client | None = None) -> list[tuple[str, str]]:
    """Return (id, title) for every collection the API offers."""
    client = client or open_client(api_url)
    return [(c.id, c.title or "") for c in client.get_collections()]


def download_asset(href: str, out_dir: str | Path, filename: str | None = None) -> Path:
    """Download one asset href into out_dir and return the local path."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = filename or Path(urlparse(href).path).name or "asset"
    target = out_dir / name
    with urllib.request.urlopen(href) as resp, open(target, "wb") as fh:
        shutil.copyfileobj(resp, fh)
    return target


def bbox_around(lat: float, lon: float, size_km: float) -> list[float]:
    """A square bbox [west, south, east, north] of size_km sides centred on lat/lon."""
    import math

    half_lat = size_km / 2 / 111.32
    half_lon = size_km / 2 / (111.32 * math.cos(math.radians(lat)))
    return [lon - half_lon, lat - half_lat, lon + half_lon, lat + half_lat]


def load_zones(path: str | Path, match: str | None = None) -> list[dict]:
    """Read zones from a JSON list of {"name", "geometry"} records or a GeoJSON FeatureCollection,
    keeping those whose name contains `match` (case-insensitive)."""
    import json

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and data.get("type") == "FeatureCollection":
        data = [{"name": f.get("properties", {}).get("name", ""), "geometry": f["geometry"]} for f in data["features"]]
    if match:
        data = [z for z in data if match.lower() in (z.get("name") or "").lower()]
    return data


def _rings(geometry: dict) -> list[list[list[float]]]:
    coords = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        return list(coords)
    if geometry["type"] == "MultiPolygon":
        return [ring for poly in coords for ring in poly]
    return []


def zones_bbox(zones: Sequence[dict], margin_km: float = 0.5) -> list[float]:
    """Extent of all zones plus margin_km on every side."""
    import math

    pts = [pt for z in zones for ring in _rings(z["geometry"]) for pt in ring]
    if not pts:
        raise ValueError("no polygons in the selected zones")
    lons, lats = [p[0] for p in pts], [p[1] for p in pts]
    dlat = margin_km / 111.32
    dlon = margin_km / (111.32 * math.cos(math.radians(sum(lats) / len(lats))))
    return [min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat]


def crop_visual(href: str, bbox: Sequence[float], out_path: str | Path, upscale: int = 4,
                outlines: Sequence[dict] | None = None, label: str | None = None) -> Path:
    """Cut bbox out of a true-colour Cloud-Optimized GeoTIFF and save it as PNG/JPEG.

    Only the needed part of the (hundreds of MB) file is read over HTTP.
    Needs the optional extras: pip install 'zkk-stac[imagery]'.
    """
    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(href) as src:
        bounds = transform_bounds("EPSG:4326", src.crs, *bbox)
        window = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
        data = src.read([1, 2, 3], window=window, boundless=True, fill_value=0)
        crs, win_transform = src.crs, src.window_transform(window)
    img = Image.fromarray(np.moveaxis(data, 0, -1).astype("uint8"))
    if upscale > 1:
        img = img.resize((img.width * upscale, img.height * upscale), Image.NEAREST)
    if outlines or label:
        _draw_overlay(img, outlines or [], crs, win_transform, upscale, label)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def _draw_overlay(img, zones, crs, win_transform, upscale, label) -> None:
    from PIL import ImageDraw
    from rasterio.warp import transform as reproject

    draw = ImageDraw.Draw(img)
    inv = ~win_transform
    for z in zones:
        for ring in _rings(z["geometry"]):
            xs, ys = reproject("EPSG:4326", crs, [p[0] for p in ring], [p[1] for p in ring])
            px = [tuple(c * upscale for c in inv * (x, y)) for x, y in zip(xs, ys)]
            if len(px) > 1:
                draw.line(px + [px[0]], fill=(255, 230, 0), width=2)
    if label:
        draw.rectangle([0, 0, 8 + 7 * len(label), 18], fill=(0, 0, 0))
        draw.text((4, 3), label, fill=(255, 255, 255))


def local_cloud_fraction(href: str, bbox: Sequence[float]) -> float | None:
    """Share (0-1) of pixels in bbox that the scene classification (SCL) marks as cloud,
    cloud shadow or no data. Tile-wide eo:cloud_cover can hide a clear spot, or a cloud over it."""
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(href) as src:
        bounds = transform_bounds("EPSG:4326", src.crs, *bbox)
        window = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
        scl = src.read(1, window=window, boundless=True, fill_value=0)
    if scl.size == 0:
        return None
    # SCL classes: 0 no data, 1 saturated, 3 cloud shadow, 8/9 cloud, 10 thin cirrus
    return float(np.isin(scl, [0, 1, 3, 8, 9, 10]).mean())
