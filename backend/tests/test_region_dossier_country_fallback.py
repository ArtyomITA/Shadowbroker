"""restcountries v3.1 e' spento (risponde 200 con {"success": false}): la scheda paese ripiega su Wikidata.

Senza il ripiego Roma usciva con popolazione 0, capitale "Unknown", nessuna lingua, area 0.
"""

from unittest.mock import MagicMock, patch

from services import region_dossier

DEPRECATED = {"success": False, "data": None, "errors": [{"code": "countries.version_deprecated"}]}


def _resp(payload, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    return r


def _row(kind, label=None, val=None, date=None):
    row = {"kind": {"value": kind}}
    if label is not None:
        row["label"] = {"value": label}
    if val is not None:
        row["val"] = {"value": str(val)}
    if date is not None:
        row["date"] = {"value": date}
    return row


ITALY_ROWS = [
    _row("capital", "Rome"),
    _row("lang", "Italian"),
    _row("cur", "euro"),
    _row("region", "Europe"),
    _row("area", val=302068000000),  # square metres, as Wikidata normalises
    _row("pop", val=60551416, date="2017-01-01T00:00:00Z"),
    _row("pop", val=58850717, date="2023-01-01T00:00:00Z"),
    _row("pop", val=59000000),  # undated: never wins over a dated one
    _row("pop", val=60317000, date="2020-01-01T00:00:00Z"),
]


def _fetch(restcountries, wikidata_rows, urls=None):
    def fake(url, **kwargs):
        if urls is not None:
            urls.append(url)
        if "restcountries.com" in url:
            if isinstance(restcountries, Exception):
                raise restcountries
            return restcountries
        return _resp({"results": {"bindings": wikidata_rows}})

    return patch.object(region_dossier, "fetch_with_curl", side_effect=fake)


def test_deprecated_answer_falls_back_to_wikidata_with_the_same_keys():
    with _fetch(_resp(DEPRECATED), ITALY_ROWS):
        data = region_dossier._fetch_country_data("IT")
    assert data["source"] == "wikidata"
    assert data["population"] == 58850717  # latest dated value
    assert data["capital"] == ["Rome"]
    assert list(data["languages"].values()) == ["Italian"]
    assert data["currencies"] == {"euro": {"name": "Euro"}}
    assert data["region"] == "Europe" and data["area"] == 302068
    assert data["flag"] == "🇮🇹"


def test_a_real_restcountries_record_is_left_alone_and_wikidata_is_not_asked():
    record = {"name": {"common": "Italy"}, "population": 59000000, "capital": ["Rome"]}
    urls: list[str] = []
    with _fetch(_resp([record]), ITALY_ROWS, urls):
        assert region_dossier._fetch_country_data("IT") is record
    assert len(urls) == 1 and "restcountries.com" in urls[0]


def test_http_error_and_network_error_also_fall_back():
    with _fetch(_resp({}, status=500), ITALY_ROWS):
        assert region_dossier._fetch_country_data("IT")["population"] == 58850717
    with _fetch(ConnectionError("down"), ITALY_ROWS):
        assert region_dossier._fetch_country_data("IT")["capital"] == ["Rome"]


def test_nothing_from_either_source_stays_empty_and_bad_codes_never_reach_the_network():
    with _fetch(_resp(DEPRECATED), []):
        assert region_dossier._fetch_country_data("XX") == {}
    urls: list[str] = []
    with _fetch(_resp(DEPRECATED), ITALY_ROWS, urls):
        for bad in ("", "ITA", '"I', "1T"):
            assert region_dossier._fetch_country_wikidata(bad) == {}
    assert urls == []


def test_the_query_asks_for_the_code_and_carries_the_wikimedia_headers():
    seen = []

    def fake(url, **kwargs):
        seen.append((url, kwargs.get("headers") or {}))
        return _resp({"results": {"bindings": []}})

    with patch.object(region_dossier, "fetch_with_curl", side_effect=fake):
        region_dossier._fetch_country_wikidata("it")
    url, headers = seen[0]
    assert "P297" in url and "IT" in url
    assert "Api-User-Agent" in headers


def test_the_dossier_shows_the_fallback_and_survives_missing_fields():
    geo = {"city": "Rome", "state": "Lazio", "country": "Italy", "country_code": "IT"}
    region_dossier.dossier_cache.clear()
    with (
        patch.object(region_dossier, "_reverse_geocode", return_value=geo),
        patch.object(region_dossier, "_fetch_wikidata_leader", return_value={"leader": "X", "government_type": "Y"}),
        patch.object(region_dossier, "_fetch_local_wiki_summary", return_value={}),
        _fetch(_resp(DEPRECATED), ITALY_ROWS),
    ):
        country = region_dossier.get_region_dossier(41.9, 12.5)["country"]
    region_dossier.dossier_cache.clear()
    assert country["population"] == 58850717 and country["capital"] == "Rome"
    assert country["languages"] == ["Italian"] and country["currencies"] == ["Euro"]
    assert country["name"] == "Italy" and country["source"] == "wikidata"
    assert country["area_km2"] == 302068 and country["flag_emoji"]
