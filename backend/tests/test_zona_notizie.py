"""search_news / brief_area: ogni voce con ora, fonte, luogo, testo; titoli uguali uniti; piu' recenti prima (D4, LEAD #1847).

Le forme dei dati sono quelle viste nel negozio vivo il 10/12 (liveuamap, canale Telegram Liveuamap, GDELT, cluster news).
"""

import pytest

import services.telemetry as telemetry
from services.openclaw_channel import _dispatch_command

LIVEUAMAP_TEXT = (
    "At least four Palestinians were killed and nine others were wounded in an Israeli air strike on Gaza City. "
    "Eyewitnesses said a warplane struck three apartments."
)


def _gdelt_gaza():
    return {
        "type": "Feature",
        "properties": {
            "name": "Gaza, Israel (general), Israel", "count": 207, "event_date": "20261210", "event_code": "130",
            "quad_class": 3, "goldstein": -10.0, "num_sources": 246, "num_articles": 897, "avg_tone": -11.2,
            "_urls_list": [
                "https://www.housebeautiful.com/design-inspiration/a74361882/kitchen-trends-2027/",
                "https://www.dw.com/en/israel-knesset-votes-on-new-coalition-government/a-80193422",
                "https://dailytimes.com.pk/1594154/rainstorm-kills-four-palestinians-in-gaza/",
                "https://avenuemail.in/navi-pillay-receives-nobel-peace-prize/",
                "https://news.antiwar.com/2026/12/10/israeli-forces-shoot-and-kill-boy-in-gaza/",
                "https://www.example.org/a", "https://www.example.org/b", "https://www.example.org/c",
            ],
            "_headlines_list": [
                "Design Inspiration",
                "Israel Knesset Votes On New Coalition Government",
                "Rainstorm Kills Four Palestinians In Gaza",
                "avenuemail.in",
                "Israeli Forces Shoot And Kill Boy In Gaza",
                "Another Story About Something Else A", "Another Story About Something Else B",
                "Another Story About Something Else C",
            ],
            "_snippets_list": ["", "", "", "", "", "", "", ""],
        },
        "geometry": {"type": "Point", "coordinates": [34.3333, 31.4167]},
    }


@pytest.fixture
def store(monkeypatch):
    snap = {
        "news": [
            {
                "title": "Nat'l Assembly votes to impeach chief justice", "link": "https://en.yna.co.kr/a",
                "published": "Thu, 10 Dec 2026 20:28:36 +0900", "source": "Yonhap", "risk_score": 1,
                "coords": [37.566, 126.978],
                "articles": [
                    {"title": "Nat'l Assembly votes to impeach chief justice", "link": "https://en.yna.co.kr/a",
                     "published": "Thu, 10 Dec 2026 20:28:36 +0900", "source": "Yonhap", "coords": [37.566, 126.978]},
                    {"title": "Houthi strikes on Saudi Arabia: lessons for Seoul", "link": "https://asiatimes.com/b",
                     "published": "Thu, 10 Dec 2026 11:20:29 +0000", "source": "Asia Times", "coords": [35.907, 127.766]},
                ],
            }
        ],
        "gdelt": [_gdelt_gaza(), {
            "properties": {"name": "Gazan, Esfahan, Iran", "count": 1, "event_date": "20261210", "event_code": "180",
                           "_headlines_list": ["The Lethal Lie About Gaza"], "_urls_list": ["https://www.jns.org/x"],
                           "_snippets_list": [""]},
            "geometry": {"type": "Point", "coordinates": [51.4128, 31.6424]}}],
        "crowdthreat": [],
        "liveuamap": [
            {"id": "1", "type": "liveuamap", "title": LIVEUAMAP_TEXT, "description": "", "lat": 31.50992, "lng": 34.4642,
             "timestamp": "4 day ago", "link": "https://israelpalestine.liveuamap.com/en/2026/6-december-08-at-least-four",
             "region": "Israel-Palestine", "category": "", "source": "https://t.me/tv360/224890"},
            {"id": "2", "type": "liveuamap", "title": "Gaza Winter Emergency Committee demands humanitarian corridors",
             "description": "", "lat": 31.51817, "lng": 34.4571, "timestamp": "3 day ago",
             "link": "https://israelpalestine.liveuamap.com/en/2026/7-december-09-gaza-winter-emergency",
             "region": "Israel-Palestine", "category": "", "source": "https://x.com/gazaofficial/status/1"},
        ],
        "frontlines": {"type": "FeatureCollection", "features": []},
        "telegram_osint": {"posts": [
            {"id": "t1", "title": LIVEUAMAP_TEXT[:150] + " https://liveuamap.com/en/2026/6", "description": LIVEUAMAP_TEXT,
             "link": "https://t.me/liveuamap/12804", "published": "2026-12-06T08:44:32+00:00",
             "source": "t.me/Liveuamap", "channel": "Liveuamap", "risk_score": 3, "coords": [31.5, 34.46],
             "source_lang": "en", "source_lang_label": "English"},
            {"id": "t2", "title": "Gaza: sirens heard", "description": "Gaza: sirens heard", "link": "https://t.me/x/2",
             "published": "2026-12-10T18:00:00+00:00", "source": "t.me/x", "channel": "x", "coords": None},
        ]},
    }
    monkeypatch.setattr(telemetry, "get_latest_data_subset_refs", lambda *names: snap)
    monkeypatch.setattr(telemetry, "get_data_version", lambda: 7)
    return snap


def _by_title(result, start):
    return next(r for r in result["results"] if r["title"].startswith(start))


def test_news_cluster_is_searched_article_by_article_with_time_and_coordinates(store):
    result = telemetry.search_news(query="houthi")
    row = result["results"][0]
    assert row["title"].startswith("Houthi") and row["source"] == "Asia Times"
    assert row["published"] == "2026-12-10T11:20Z"
    assert (row["lat"], row["lng"]) == (35.907, 127.766)  # the news store keeps `coords`, not lat/lng


def test_cluster_top_article_is_not_counted_twice(store):
    row = _by_title(telemetry.search_news(query="impeach"), "Nat'l")
    assert row["published"] == "2026-12-10T11:28Z"  # 20:28 at +09:00
    assert "repeats" not in row


def test_liveuamap_row_gets_hour_origin_and_place(store):
    row = _by_title(telemetry.search_news(query="warplane"), "At least four")
    assert row["published"] == "2026-12-06T08:00Z"
    assert row["origin"] == "t.me/tv360/224890" and row["place"] == "Israel-Palestine"
    assert row["source"] == "liveuamap" and row["title"] == LIVEUAMAP_TEXT  # old keys untouched


def test_relay_of_the_same_text_is_one_row(store):
    result = telemetry.search_news(query="warplane")
    rows = [r for r in result["results"] if r["title"].startswith("At least four")]
    assert len(rows) == 1  # the Telegram copy is cut at 150 characters and ends with a link
    assert rows[0]["source_layer"] == "liveuamap" and rows[0]["repeats"] == 2 and rows[0]["also_in"] == ["telegram_osint"]


def test_telegram_row_has_its_time(store):
    row = _by_title(telemetry.search_news(query="sirens"), "Gaza: sirens")
    assert row["published"] == "2026-12-10T18:00Z" and "lat" in row


def test_summary_equal_to_the_title_is_dropped_a_longer_one_is_kept(store):
    short = _by_title(telemetry.search_news(query="sirens"), "Gaza: sirens")
    assert short["summary"] == ""  # the post description was the title again
    same = telemetry.search_news(query="warplane", limit=1)["results"][0]
    assert same["summary"] == ""  # the merged Telegram copy only repeated the title
    longer = LIVEUAMAP_TEXT + " Rescue teams are at the scene."
    store["telegram_osint"]["posts"][0]["description"] = longer
    merged = telemetry.search_news(query="warplane", limit=1)["results"][0]
    assert merged["source_layer"] == "liveuamap" and merged["summary"] == longer  # the copy had the text the first one lacks


def test_gdelt_place_carries_real_headlines_the_topic_first(store):
    row = _by_title(telemetry.search_news(query="gaza"), "Gaza, Israel")
    assert row["kind"] == "place" and row["risk_score"] == 207 and row["published"] == "2026-12-10"
    assert (row["n_articles"], row["n_sources"], row["tone"], row["goldstein"], row["event_kind"]) == (897, 246, -11.2, -10.0, "threaten")
    titles = [h["title"] for h in row["headlines"]]
    assert titles[:2] == ["Rainstorm Kills Four Palestinians In Gaza", "Israeli Forces Shoot And Kill Boy In Gaza"]
    assert "Design Inspiration" not in titles and "avenuemail.in" not in titles  # stubs built from the link
    assert row["headlines"][0]["host"] == "dailytimes.com.pk" and row["headlines"][0]["url"].startswith("https://dailytimes")
    assert len(titles) == 5 and row["headlines_more"] == 1  # 6 real headlines, 5 shown


def test_old_keys_of_every_row_are_still_there(store):
    for row in telemetry.search_news(query="gaza", limit=50)["results"]:
        assert {"source_layer", "title", "summary", "source", "link", "lat", "lng", "risk_score"} <= set(row)


def test_same_place_twice_stays_two_rows_with_their_own_headlines(store):
    second = _gdelt_gaza()
    second["properties"]["_headlines_list"] = ["Only The Second Row Has This Headline"]
    second["properties"]["_urls_list"] = ["https://www.example.org/second"]
    store["gdelt"].append(second)
    places = [r for r in telemetry.search_news(query="gaza", limit=50)["results"] if r["title"].startswith("Gaza, Israel")]
    assert len(places) == 2 and all("repeats" not in r for r in places)  # merging them would drop the second row's headlines
    assert places[1]["headlines"][0]["title"] == "Only The Second Row Has This Headline"


def test_default_order_is_layer_order_and_matched_counts_everything(store):
    result = telemetry.search_news(query="gaza", limit=3)
    assert [r["source_layer"] for r in result["results"]] == ["gdelt", "gdelt", "liveuamap"]
    assert result["truncated"] is True and result["matched"] == 5
    assert result["by_layer"] == {"gdelt": 2, "liveuamap": 2, "telegram_osint": 1}  # the relay is merged: 2 + 2 + 1


def test_not_cut_has_no_by_layer(store):
    result = telemetry.search_news(query="gaza", limit=10)
    assert result["truncated"] is False and "by_layer" not in result and result["matched"] == len(result["results"])


def test_recent_first_newest_on_top_places_keep_a_third(store):
    result = telemetry.search_news(query="gaza", limit=3, recent_first=True, center=(31.5, 34.45))
    rows = result["results"]
    assert len(rows) == 3 and result["truncated"] is True
    published = [r.get("published") or "" for r in rows]
    assert published == sorted(published, reverse=True)
    assert [r["title"] for r in rows if r.get("kind") == "place"] == ["Gaza, Israel (general), Israel"]  # 3 // 3 = 1 slot, the busiest place
    assert rows[0]["title"] == "Gaza: sirens heard" and rows[1].get("kind") == "place"  # today's rows first


def test_places_take_the_slots_the_articles_leave_empty(store):
    result = telemetry.search_news(query="gaza", limit=10, recent_first=True)
    assert len(result["results"]) == 5 and result["truncated"] is False


def _only(monkeypatch, **layers):
    snap = {"news": [], "gdelt": [], "crowdthreat": [], "liveuamap": [], "frontlines": [], "telegram_osint": [], **layers}
    monkeypatch.setattr(telemetry, "get_latest_data_subset_refs", lambda *names: snap)
    monkeypatch.setattr(telemetry, "get_data_version", lambda: 8)


def _place(name, count):
    return {"properties": {"name": name, "count": count, "event_date": "20261210"}, "geometry": {"type": "Point", "coordinates": [1, 2]}}


def test_places_fill_the_slots_when_there_are_few_articles(monkeypatch):
    places = [_place(f"Kyiv district {n}", 10 - n) for n in range(5)]
    news = [{"title": "Kyiv talks", "published": "Thu, 10 Dec 2026 10:00:00 +0000", "source": "Reuters", "coords": [50, 30]}]
    _only(monkeypatch, news=news, gdelt=places)
    result = telemetry.search_news(query="kyiv", limit=6, recent_first=True)
    assert len(result["results"]) == 6 and result["truncated"] is False  # 1 article + 5 places: the place slots are not wasted
    result = telemetry.search_news(query="kyiv", limit=3, recent_first=True)
    kinds = sorted(r.get("kind", "news") for r in result["results"])
    assert kinds == ["news", "place", "place"]  # 1 article, so the places get the 2 other slots
    assert [r["title"] for r in result["results"] if r.get("kind") == "place"] == ["Kyiv district 0", "Kyiv district 1"]


def test_a_place_and_an_article_with_the_same_words_are_both_kept(monkeypatch):
    _only(monkeypatch, news=[{"title": "Kyiv", "source": "Reuters"}], gdelt=[_place("Kyiv", 5)])
    rows = telemetry.search_news(query="kyiv")["results"]
    assert sorted(r["source_layer"] for r in rows) == ["gdelt", "news"]


def test_distance_from_the_centre_flags_a_false_match(store):
    rows = {r["title"]: r for r in telemetry.search_news(query="gaza", limit=10, center=(31.5, 34.45))["results"]}
    assert rows["Gaza, Israel (general), Israel"]["distance_km"] < 15
    assert rows["Gazan, Esfahan, Iran"]["distance_km"] > 1500
    assert "distance_km" not in telemetry.search_news(query="gaza")["results"][0]


def test_compact_keeps_the_new_fields_and_drops_the_empty_ones(store):
    out = _dispatch_command("search_news", {"query": "warplane", "compact": True})
    row = out["data"]["results"][0]
    assert row["published"] == "2026-12-06T08:00Z" and row["origin"] == "t.me/tv360/224890" and "summary" not in row
    assert out["data"]["matched"] == 1


def test_brief_area_asks_for_recent_first_with_its_centre(monkeypatch):
    seen = {}
    monkeypatch.setattr(telemetry, "entities_near", lambda **kw: {"results": [], "version": 1, "truncated": False})
    monkeypatch.setattr(telemetry, "search_news", lambda **kw: seen.update(kw) or {"results": [], "version": 1, "truncated": False})
    _dispatch_command("brief_area", {"lat": 31.5, "lng": 34.45, "query": "gaza", "context": False, "news_limit": 20})
    assert seen == {"query": "gaza", "limit": 20, "recent_first": True, "center": (31.5, 34.45)}
    seen.clear()
    _dispatch_command("brief_area", {"lat": "31.5", "lng": "34.45", "query": "gaza", "context": False})
    assert seen["limit"] == 10 and seen["center"] == (31.5, 34.45)


@pytest.mark.parametrize(
    "value, expected",
    [
        ("Thu, 10 Dec 2026 20:28:36 +0900", "2026-12-10T11:28Z"),
        ("2026-12-10T19:44:32+00:00", "2026-12-10T19:44Z"),
        ("2026-12-10T19:44:32Z", "2026-12-10T19:44Z"),
        ("2026-12-10T19:44:32", "2026-12-10T19:44Z"),
        ("20261210", "2026-12-10"),
        ("2026-12-10", "2026-12-10"),
        (1796925600, "2026-12-10T18:00Z"),
        (1796925600000, "2026-12-10T18:00Z"),
        ("1 day ago", None),
        ("", None),
        (None, None),
        (True, None),
    ],
)
def test_iso_utc(value, expected):
    assert telemetry._iso_utc(value) == expected


@pytest.mark.parametrize(
    "link, expected",
    [
        ("https://liveuamap.com/en/2026/10-december-19-russia-struck-the-southern-bridge", "2026-12-10T19:00Z"),
        ("https://israelpalestine.liveuamap.com/en/2026/6-december-05-in-a-joint-statement", "2026-12-06T05:00Z"),
        ("https://liveuamap.com/en/2026/10-december-06-1-person-killed-38-wounded", "2026-12-10T06:00Z"),
        ("https://liveuamap.com/en/2026/31-february-10-x", None),
        ("https://liveuamap.com/en/2026/10-smarch-10-x", None),
        ("https://liveuamap.com/en/2026/10-december-99-x", "2026-12-10"),
        ("https://liveuamap.com/en/2026/10-december-24-x", "2026-12-10"),
        ("https://liveuamap.com/en/2026/10-december-23-x", "2026-12-10T23:00Z"),
        ("", None),
    ],
)
def test_liveuamap_time(link, expected):
    assert telemetry._liveuamap_time(link) == expected


def test_title_key_ignores_case_links_and_cut():
    full = "Russia struck the Southern Bridge in Kyiv, Mayor Vitali Klitschko reported. The attack also damaged the metro."
    cut = full[:90].upper() + " https://liveuamap.com/en/2026/10-december-19-russia"
    assert telemetry._title_key(full)[:60] == telemetry._title_key(cut)[:60]
    assert telemetry._title_key("") == "" and telemetry._title_key("https://x.org/a") == ""
