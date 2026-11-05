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
    monkeypatch.setattr(upstream, "_civitai_get", lambda path, params, token: _body(**extra))
    d = upstream.civitai_describe(version_id=2254989)
    assert bool(d["download_blocked"]) is blocked
    if blocked:
        assert use in d["download_blocked"] and "not allowed downloads" in d["download_blocked"]
    assert d["file_count"] == 1                      # the rest of the description is unchanged
