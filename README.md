# ZKK: STAC search

A small command-line tool and Python library for finding and downloading
satellite imagery from [STAC](https://stacspec.org) APIs, built on
[pystac-client](https://github.com/stac-utils/pystac-client).

By default it searches Sentinel-2 Level-2A imagery on the free
[Earth Search](https://earth-search.aws.element84.com/v1) API. Use `--api` for any other STAC API.

## Install

```bash
pip install -e '.[dev]'
```

## Command line

Find the clearest recent scenes over an area (bbox is `west,south,east,north` in degrees):

```bash
stac-search search --bbox 69.2,41.2,69.4,41.4 --date 2026-11-01/2026-11-30 --max-cloud 20
```

```
ID                        DATE                 CLOUD %
S2A_42TWL_20261123_0_L2A  2026-11-23T06:17:55  5.6
S2A_42TWL_20261116_1_L2A  2026-11-16T06:27:51  0.0
```

Other output formats: `-f json` (summaries) or `-f geojson` (full STAC items).
Choose other collections with `-c`, e.g. `-c landsat-c2-l2`; list them with:

```bash
stac-search collections
```

Download assets of one item (default asset: `thumbnail`; others include `visual`, `red`, `nir`):

```bash
stac-search download S2A_42TWL_20261123_0_L2A -a thumbnail -a visual -o downloads
```

## Python

```python
from zkk_stac import search

for item in search(bbox=[69.2, 41.2, 69.4, 41.4], datetime="2026-11", max_cloud=10, limit=5):
    print(item.id, item.cloud_cover, item.assets["visual"])
```

Pass `raw=True` to get `pystac.Item` objects instead of summaries.

## Tests

```bash
pytest               # all tests
pytest -m "not live" # skip the test that calls Earth Search
```
