"""Offline parser checks for the RONA catalog HTML adapter."""

from pathlib import Path

from tracker.retailers.rona_ca import parse_rona_search_html

FIXTURE = Path(__file__).parent / "fixtures" / "rona_search_sample.html"


def test_parse_rona_search_sample() -> None:
    html = FIXTURE.read_text(encoding="utf-8")
    items = parse_rona_search_html(html)
    assert len(items) >= 3

    first = next(i for i in items if i["sku"] == "00277649")
    assert first["sale_price"] == 128.0
    assert first["regular_price"] == 219.0
    assert first["is_price_drop"] is True
    assert "DEWALT" in first["brand"].upper() or "DEWALT" in first["name"].upper()
    assert first["url"].startswith("https://www.rona.ca/en/product/")


if __name__ == "__main__":
    test_parse_rona_search_sample()
    print("ok")
