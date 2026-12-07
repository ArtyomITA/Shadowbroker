"""show_article: apre solo notizie gia' nel feed, e' un comando di vista (ogni tier).

Port di upstream 7598af7. Differenza voluta: a monte richiede il tier "full"; qui e'
come map_focus, perche' sposta solo cio' che l'operatore guarda.
"""
import pytest

from services.openclaw_channel import (
    CommandChannel,
    VIEW_COMMANDS,
    WRITE_COMMANDS,
    _dispatch_command,
)
from services.openclaw_routing import route_query


@pytest.fixture
def news(monkeypatch):
    import services.fetchers._store as store

    rows = [
        {"title": "Port traffic update", "summary": "Container arrivals", "link": "https://news.example/port", "coords": [0, 0]},
        {"title": "Storm warning", "link": "https://news.example/storm"},
    ]
    monkeypatch.setattr(store, "get_latest_data_subset_refs", lambda *keys: {"news": rows})
    import routers.ai_intel as router

    queued = []
    monkeypatch.setattr(router, "push_agent_action", queued.append)
    return rows, queued


def test_queues_existing_article_without_claiming_display(news):
    rows, queued = news
    result = _dispatch_command("show_article", {"query": "port"})
    assert result["ok"] is True
    assert result["data"]["queued"] is True
    assert result["data"]["displayed"] is False
    assert queued == [
        {"action": "open_article", "source": "show_article", "article": {"query": rows[0]["title"], "url": rows[0]["link"]}}
    ]


def test_exact_url_wins_over_a_conflicting_query(news):
    rows, queued = news
    result = _dispatch_command("show_article", {"url": rows[1]["link"], "query": "port"})
    assert result["ok"] is True
    assert queued[0]["article"]["url"] == rows[1]["link"]


@pytest.mark.parametrize("args", [{}, {"query": "missing"}, {"url": "https://unrelated.example/", "query": "port"}])
def test_missing_and_arbitrary_articles_are_not_queued(news, args):
    _, queued = news
    assert _dispatch_command("show_article", args)["ok"] is False
    assert queued == []


def test_is_a_view_command_allowed_on_every_tier(news):
    _, queued = news
    assert "show_article" in VIEW_COMMANDS
    assert "show_article" not in WRITE_COMMANDS
    result = CommandChannel().submit_command("show_article", {"query": "storm"}, access_tier="restricted")
    assert result.get("ok") is not False, result
    assert any(a["article"]["url"] == "https://news.example/storm" for a in queued)


def test_tool_manifest_lists_show_article_as_view():
    import inspect
    import routers.ai_intel as router

    # Il descrittore e la voce "commands" devono esserci, o un agente non lo scopre.
    src = inspect.getsource(router.agent_tool_manifest)
    assert '"name": "show_article"' in src and '"type": "view"' in src.split('"name": "show_article"', 1)[1][:60]
    assert '"show_article": {' in inspect.getsource(router)


@pytest.mark.parametrize(
    "text,args",
    [
        ("open an article about port", {"query": "port"}),
        ("show me the story about storm warning", {"query": "storm warning"}),
        ("open article https://news.example/port", {"url": "https://news.example/port"}),
    ],
)
def test_natural_language_router_knows_article_actions(text, args):
    plan = route_query(text)
    assert plan["recommended"] == {"cmd": "show_article", "args": args}
