from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from zkk_stac import cli
from zkk_stac import core as s


def fake_item(item_id="S2A_TEST", cloud=3.5):
    return SimpleNamespace(
        id=item_id,
        collection_id="sentinel-2-l2a",
        datetime=datetime(2026, 11, 23, 6, 17, tzinfo=timezone.utc),
        properties={"eo:cloud_cover": cloud},
        bbox=(69.0, 41.0, 70.0, 42.0),
        assets={"thumbnail": SimpleNamespace(href="https://example.com/a/preview.jpg")},
        to_dict=lambda: {"type": "Feature", "id": item_id},
    )


def fake_client(items):
    client = MagicMock()
    client.search.return_value.items.return_value = iter(items)
    return client


def test_search_builds_query_and_summarises():
    client = fake_client([fake_item()])
    out = s.search(bbox=[69, 41, 70, 42], datetime="2026-11", max_cloud=20, limit=5, client=client)

    kwargs = client.search.call_args.kwargs
    assert kwargs["bbox"] == [69, 41, 70, 42]
    assert kwargs["collections"] == ["sentinel-2-l2a"]
    assert kwargs["query"] == {"eo:cloud_cover": {"lte": 20}}
    assert kwargs["max_items"] == 5
    assert out[0].id == "S2A_TEST"
    assert out[0].cloud_cover == 3.5
    assert out[0].datetime.startswith("2026-11-23T06:17")
    assert out[0].assets["thumbnail"].endswith("preview.jpg")


def test_search_without_cloud_filter_sends_no_query():
    client = fake_client([])
    assert s.search(client=client) == []
    assert client.search.call_args.kwargs["query"] is None


@pytest.mark.parametrize("kwargs", [{"bbox": [1, 2, 3]}, {"max_cloud": 150}])
def test_search_rejects_bad_input(kwargs):
    with pytest.raises(ValueError):
        s.search(client=MagicMock(), **kwargs)


def test_cli_bbox_parsing():
    assert cli._bbox("69.2,41.2,69.4,41.4") == [69.2, 41.2, 69.4, 41.4]
    with pytest.raises(Exception):
        cli._bbox("1,2,3")


def test_cli_search_table(monkeypatch, capsys):
    monkeypatch.setattr(s, "open_client", lambda url: fake_client([fake_item()]))
    assert cli.main(["search", "--bbox", "69,41,70,42", "--max-cloud", "10"]) == 0
    out = capsys.readouterr().out
    assert "S2A_TEST" in out and "3.5" in out


def test_cli_search_geojson(monkeypatch, capsys):
    monkeypatch.setattr(s, "open_client", lambda url: fake_client([fake_item()]))
    assert cli.main(["search", "-f", "geojson"]) == 0
    assert '"FeatureCollection"' in capsys.readouterr().out


def test_cli_download_unknown_asset(monkeypatch, capsys):
    monkeypatch.setattr(s, "open_client", lambda url: fake_client([fake_item()]))
    assert cli.main(["download", "S2A_TEST", "-a", "red"]) == 1
    assert "Available: thumbnail" in capsys.readouterr().err


def test_cli_download(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(s, "open_client", lambda url: fake_client([fake_item()]))
    calls = []
    monkeypatch.setattr(s, "download_asset", lambda href, out, name: calls.append((href, name)) or tmp_path / name)
    assert cli.main(["download", "S2A_TEST", "-o", str(tmp_path)]) == 0
    assert calls == [("https://example.com/a/preview.jpg", "S2A_TEST_thumbnail.jpg")]


@pytest.mark.live
def test_live_earth_search():
    items = s.search(bbox=[69.2, 41.2, 69.4, 41.4], datetime="2026-11-01/2026-11-30", max_cloud=20, limit=2)
    assert items and all(i.cloud_cover <= 20 for i in items)


@pytest.mark.live
def test_live_download_thumbnail(tmp_path):
    item = s.search(bbox=[69.2, 41.2, 69.4, 41.4], datetime="2026-11-01/2026-11-30", limit=1)[0]
    path = s.download_asset(item.assets["thumbnail"], tmp_path, "thumb.jpg")
    assert path.read_bytes()[:3] == b"\xff\xd8\xff"  # JPEG header


def test_bbox_around_is_square_in_km():
    w, so, e, n = s.bbox_around(52.59, 41.50, 2)
    assert abs((n - so) * 111.32 - 2) < 1e-6
    assert w < 41.50 < e and so < 52.59 < n
    assert e - w > n - so  # longitude degrees are shorter away from the equator


@pytest.mark.live
def test_live_snapshot(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    bbox = s.bbox_around(52.59, 41.50, 1)
    item = s.search(ids=["S2C_37UFU_20261031_0_L2A"])[0]
    assert s.local_cloud_fraction(item.assets["scl"], bbox) < 0.1
    path = s.crop_visual(item.assets["visual"], bbox, tmp_path / "x.png")
    assert path.stat().st_size > 1000


def test_load_zones_and_bbox(tmp_path):
    import json

    sq = [[[70.0, 54.0], [70.01, 54.0], [70.01, 54.01], [70.0, 54.01], [70.0, 54.0]]]
    zones = [
        {"name": "ТОК с. Котовское", "geometry": {"type": "MultiPolygon", "coordinates": [sq]}},
        {"name": "Весовая с. Каражар", "geometry": {"type": "Polygon", "coordinates": sq}},
    ]
    f = tmp_path / "z.json"
    f.write_text(json.dumps(zones, ensure_ascii=False), encoding="utf-8")
    picked = s.load_zones(f, "котовское")
    assert [z["name"] for z in picked] == ["ТОК с. Котовское"]
    w, so, e, n = s.zones_bbox(picked, margin_km=0)
    assert (w, so, e, n) == (70.0, 54.0, 70.01, 54.01)
    w2, so2, *_ = s.zones_bbox(picked, margin_km=1)
    assert w2 < w and so2 < so
