"""The Download page's Civitai description: it says up front when the creator has not allowed downloads."""
from __future__ import annotations

import pytest

from server.hub import upstream


def _body(**extra):
    return {"name": "v1", "model": {"name": "Wan Video 2.5"},
            "files": [{"name": "a.zip", "type": "Training Data", "sizeKB": 10, "metadata": {"format": "Other"}}], **extra}


@pytest.mark.parametrize("use, blocked", [("Download", False), (None, False), ("ExternalGeneration", True), ("Generation", True)])
def test_download_blocked_follows_the_creators_usage_control(monkeypatch, use, blocked):
    extra = {} if use is None else {"usageControl": use}
    monkeypatch.setattr(upstream, "_civitai_get", lambda path, params, token, base=None: _body(**extra))
    d = upstream.civitai_describe(version_id=2254989)
    assert bool(d["download_blocked"]) is blocked
    if blocked:
        assert use in d["download_blocked"] and "not allowed downloads" in d["download_blocked"]
    assert d["file_count"] == 1                      # the rest of the description is unchanged


# ---- the two Civitai sites ----

def test_civitai_base_knows_the_two_sites_and_nothing_else():
    assert upstream.civitai_base(None) == upstream.civitai_base("") == upstream.CIVITAI_BASE
    assert upstream.civitai_base("civitai.red") == "https://civitai.red"
    with pytest.raises(ValueError):
        upstream.civitai_base("evil.example")


def test_search_and_describe_ask_the_chosen_site(monkeypatch):
    asked = []

    def fake(path, params, token, base=None):
        asked.append(base)
        return {"items": [{"id": 5, "name": "m", "modelVersions": [{"id": 6}]}]} if path.endswith("/models") else _body()

    monkeypatch.setattr(upstream, "_civitai_get", fake)
    red = upstream.civitai_search(q="x", site="civitai.red")
    assert asked[-1] == "https://civitai.red" and red[0]["site"] == "civitai.red" and red[0]["url"] == "https://civitai.red/models/5"
    com = upstream.civitai_search(q="x")
    assert asked[-1] == upstream.CIVITAI_BASE and com[0]["site"] == "civitai.com"
    assert upstream.civitai_describe(version_id=6, site="civitai.red")["site"] == "civitai.red" and asked[-1] == "https://civitai.red"
