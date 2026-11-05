"""What a Civitai download carries besides the model file: model card, Civitai's metadata, preview image."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ingester import civitai_card as card
from ingester import civitai_source
from tests.unit.test_civitai import _Server, servers  # noqa: F401  (the local-server helper and its fixture)

IMG = b"\xff\xd8\xff\xdb fake jpeg bytes"


# ---- HTML -> Markdown ----

def test_html_description_becomes_markdown():
    md = card.html_to_markdown('<p><strong>Classic</strong> pin-up &amp; <em>fantasy</em>.</p><ul><li>one</li><li>two</li></ul>'
                               '<p>See <a href="https://example.org/x">this</a>.<br>Next line</p>')
    assert "**Classic** pin-up & *fantasy*." in md
    assert "- one" in md and "- two" in md
    assert "[this](https://example.org/x)" in md and "Next line" in md


def test_a_space_inside_the_emphasis_tag_does_not_break_the_markdown():
    # real Civitai text: "<strong>Classic</strong> pin-up infused with<strong> dark fantasy</strong> flair"
    md = card.html_to_markdown("<p><strong>Classic</strong> pin-up infused with<strong> dark fantasy </strong>flair <em> soft</em><b></b></p>")
    assert md == "**Classic** pin-up infused with **dark fantasy** flair *soft*"


def test_scripts_styles_images_and_unsafe_links_are_dropped():
    md = card.html_to_markdown('<script>alert(1)</script><style>p{}</style><p>hi <img src="http://x/y.png"> <a href="javascript:alert(1)">bad</a> '
                               '<a href="https://ok.example">good</a></p>')
    assert "alert" not in md and "p{}" not in md and "y.png" not in md and "javascript" not in md
    assert "bad" in md and "[good](https://ok.example)" in md


def test_nothing_in_nothing_out_and_the_length_is_capped():
    assert card.html_to_markdown(None) == "" and card.html_to_markdown("") == ""
    assert len(card.html_to_markdown("<p>" + "x" * 50_000 + "</p>")) <= card.MAX_DESCRIPTION


# ---- the pieces ----

def test_stem_info_and_preview_url():
    assert card.stem_of("foo.safetensors") == "foo" and card.stem_of("a.b.zip") == "a.b" and card.stem_of("noext") == "noext"
    meta = {"id": 1, "stats": {"downloadCount": 99}, "name": "v1"}
    info = json.loads(card.info_json(meta))
    assert "stats" not in info and info["name"] == "v1"
    u = "https://image.civitai.com/k/uuid/original=true/1.jpeg"
    assert card.preview_url({"images": [{"type": "video", "url": "https://x/v.mp4"}, {"type": "image", "url": u}]}) == \
        "https://image.civitai.com/k/uuid/width=450/1.jpeg"
    assert card.preview_url({"images": []}) is None and card.preview_url({}) is None


def test_the_model_card_says_what_the_model_is():
    meta = {"id": 9, "name": "v1.0", "baseModel": "SDXL 1.0", "trainedWords": ["pulp pinup,", "dark fantasy"], "description": "<p>Use <b>weight 0.8</b></p>",
            "model": {"name": "Pulp Pinup", "type": "LORA"}}
    model = {"creator": {"username": "ArsMachina"}, "tags": ["style", "pin-up"], "allowNoCredit": False, "allowCommercialUse": ["Image", "RentCivit"],
             "allowDerivatives": False, "allowDifferentLicense": False, "description": "<p>Classic <em>pin-up</em> style.</p>"}
    text = card.model_card(meta, model, [{"name": "p.safetensors", "type": "Model", "size": 229_000_000, "sha256": "ab" * 32}],
                           "https://civitai.red/models/7?modelVersionId=9", "p.preview.jpeg")
    assert text.startswith("---\ntags:\n- \"civitai\"\n- \"lora\"\n- \"style\"")
    assert "# Pulp Pinup" in text and "![preview](p.preview.jpeg)" in text
    assert "- **Base model:** SDXL 1.0" in text and "- **Creator:** ArsMachina" in text
    assert "`pulp pinup`" in text and "`dark fantasy`" in text
    assert "- **Credit to the creator:** required" in text and "- **Commercial use:** Image, RentCivit" in text
    assert "Classic *pin-up* style." in text and "Use **weight 0.8**" in text
    assert "| p.safetensors | Model | 229.0 MB | `abababababababab` |" in text
    assert "https://civitai.red/models/7?modelVersionId=9" in text


def test_the_model_card_still_works_without_the_model_details():
    text = card.model_card({"id": 9, "name": "v1", "model": {"name": "M", "type": "Checkpoint"}}, {}, [], "https://civitai.com/models/1", None)
    assert "# M" in text and "Creator" not in text and "Credit" not in text and "![preview]" not in text


def test_file_names_with_spaces_stay_one_link():
    text = card.model_card({"id": 1, "model": {"name": "M"}}, {}, [], "https://civitai.com/models/1", "my model.preview.jpeg")
    assert "![preview](my%20model.preview.jpeg)" in text


# ---- a whole fetch against local servers (Civitai's API and its image host) ----

def _version(images=None, files=None):
    files = files or [{"name": "pinup.safetensors", "type": "Model", "format": "SafeTensor", "sizeKB": 1,
                       "downloadUrl": "{base}/api/download/models/9", "hashes": {}}]
    return {"id": 9, "modelId": 7, "name": "v1", "baseModel": "SDXL 1.0", "trainedWords": ["pulp pinup"], "stats": {"downloadCount": 5},
            "model": {"name": "Pulp Pinup", "type": "LORA", "nsfw": False}, "images": images or [], "files": files}


def _civitai(servers, monkeypatch, *, images=True, model_ok=True, image_status=200):
    """A fake Civitai: the API (version, model, download) and an image host. Returns (api, image_host)."""
    img = servers(lambda path, headers: (image_status, {"Content-Type": "image/jpeg"} if image_status == 200 else {}, IMG if image_status == 200 else b""))
    monkeypatch.setattr(civitai_source, "_is_civitai_host", lambda host: host in ("127.0.0.1", "localhost"))

    def api(path, headers):
        base = f"http://{headers['Host']}"
        if path.startswith("/api/v1/model-versions/"):
            imgs = [{"type": "image", "url": img.url + "/k/u/original=true/1.jpeg"}] if images else []
            body = json.dumps(_version(imgs)).replace("{base}", base)
            return 200, {"Content-Type": "application/json"}, body.encode()
        if path.startswith("/api/v1/models/"):
            if not model_ok:
                return 500, {}, b"{}"
            return 200, {"Content-Type": "application/json"}, json.dumps({"creator": {"username": "ArsMachina"}, "tags": ["style"], "allowNoCredit": True}).encode()
        return 200, {"Content-Type": "application/octet-stream"}, b"weights"
    return servers(api), img


def _names(snap):
    return sorted(f.name for f in snap.files + snap.extra_files)


def test_a_fetch_adds_the_card_the_metadata_and_the_preview(servers, monkeypatch, tmp_path: Path):
    api, img = _civitai(servers, monkeypatch)
    snap = civitai_source.fetch(9, tmp_path / "s", token="t", api_base=api.url)
    assert _names(snap) == ["README.md", "pinup.civitai.info", "pinup.preview.jpeg", "pinup.safetensors"]
    assert [f.name for f in snap.files] == ["pinup.safetensors"]                       # the model files themselves are untouched
    extra = {f.name: f for f in snap.extra_files}
    assert extra["pinup.preview.jpeg"].local_path.read_bytes() == IMG
    assert img.seen[0]["path"].startswith("/k/u/width=450/") and "authorization" not in img.seen[0]      # a small copy, and no API key to the image host
    info = json.loads(extra["pinup.civitai.info"].local_path.read_text())
    assert info["trainedWords"] == ["pulp pinup"] and "stats" not in info
    readme = extra["README.md"].local_path.read_text()
    assert "# Pulp Pinup" in readme and "![preview](pinup.preview.jpeg)" in readme and "ArsMachina" in readme and "`pulp pinup`" in readme
    assert all(f.sha256 == hashlib.sha256(f.local_path.read_bytes()).hexdigest() for f in snap.extra_files)


def test_two_model_files_each_get_their_own_metadata_and_preview_name(servers, monkeypatch, tmp_path: Path):
    api, _ = _civitai(servers, monkeypatch)
    two = _version([{"type": "image", "url": "http://127.0.0.1:1/k/u/original=true/1.jpeg"}], files=[
        {"name": "a.safetensors", "type": "Model", "format": "SafeTensor", "sizeKB": 1, "downloadUrl": api.url + "/api/download/models/9", "hashes": {}},
        {"name": "b.safetensors", "type": "Model", "format": "SafeTensor", "sizeKB": 1, "downloadUrl": api.url + "/api/download/models/9", "hashes": {}}])
    monkeypatch.setattr(civitai_source, "_get_json", lambda url, token=None: two if "model-versions" in url else {})
    monkeypatch.setattr(civitai_source, "_fetch_preview", lambda url: (IMG, ".jpeg"))
    snap = civitai_source.fetch(9, tmp_path / "s", token="t", api_base=api.url)
    assert _names(snap) == ["README.md", "a.civitai.info", "a.preview.jpeg", "a.safetensors", "b.civitai.info", "b.preview.jpeg", "b.safetensors"]


def test_a_missing_preview_never_fails_the_download(servers, monkeypatch, tmp_path: Path):
    api, _ = _civitai(servers, monkeypatch, image_status=404)
    snap = civitai_source.fetch(9, tmp_path / "s", token="t", api_base=api.url)
    assert _names(snap) == ["README.md", "pinup.civitai.info", "pinup.safetensors"]
    assert "![preview]" not in {f.name: f for f in snap.extra_files}["README.md"].local_path.read_text()


def test_unknown_model_details_leave_those_parts_out_but_keep_the_card(servers, monkeypatch, tmp_path: Path):
    api, _ = _civitai(servers, monkeypatch, model_ok=False)
    snap = civitai_source.fetch(9, tmp_path / "s", token="t", api_base=api.url)
    readme = {f.name: f for f in snap.extra_files}["README.md"].local_path.read_text()
    assert "# Pulp Pinup" in readme and "Creator" not in readme and "`pulp pinup`" in readme


def test_a_version_without_images_has_no_preview(servers, monkeypatch, tmp_path: Path):
    api, img = _civitai(servers, monkeypatch, images=False)
    snap = civitai_source.fetch(9, tmp_path / "s", token="t", api_base=api.url)
    assert _names(snap) == ["README.md", "pinup.civitai.info", "pinup.safetensors"] and img.seen == []


def test_a_preview_on_a_host_that_is_not_civitai_is_not_fetched(servers, monkeypatch, tmp_path: Path):
    stranger = servers(lambda path, headers: (200, {"Content-Type": "image/jpeg"}, IMG))
    monkeypatch.setattr(civitai_source, "_is_civitai_host", lambda host: False)                           # nothing counts as Civitai
    assert civitai_source._fetch_preview(stranger.url + "/k/u/width=450/1.jpeg") is None and stranger.seen == []


def test_the_same_version_downloaded_twice_gives_the_same_commit(servers, monkeypatch, tmp_path: Path):
    api, _ = _civitai(servers, monkeypatch)
    a = civitai_source.fetch(9, tmp_path / "a", token="t", api_base=api.url)
    b = civitai_source.fetch(9, tmp_path / "b", token="t", api_base=api.url)
    assert civitai_source.to_staged_snapshot(a).commit == civitai_source.to_staged_snapshot(b).commit


def test_the_extras_are_stored_with_the_model_and_readable_through_the_store(servers, monkeypatch, repo, tmp_path: Path):
    from ingester import transaction
    api, _ = _civitai(servers, monkeypatch)
    snap = civitai_source.fetch(9, tmp_path / "s", token="t", api_base=api.url)
    staged = civitai_source.to_staged_snapshot(snap)
    assert transaction.ingest(repo, staged, source_kind="civitai", source_ref="x").published
    files = {f.path for f in repo.list_files(staged.repo_id, "main")}
    assert files == {"README.md", "pinup.civitai.info", "pinup.preview.jpeg", "pinup.safetensors"}
    with repo.open_blob(repo.get_file(staged.repo_id, "main", "pinup.preview.jpeg").digest) as fh:
        assert fh.read() == IMG


def test_downloading_an_older_version_again_adds_the_card_and_keeps_the_old_revision(servers, monkeypatch, repo, tmp_path: Path):
    """A version stored before the card existed (model file only) gets the new files when it is downloaded again."""
    from ingester import transaction
    api, _ = _civitai(servers, monkeypatch)
    real = civitai_source._build_extras
    monkeypatch.setattr(civitai_source, "_build_extras", lambda *a, **k: [])                   # how 0.3 stored it: the model file only
    old = civitai_source.to_staged_snapshot(civitai_source.fetch(9, tmp_path / "old", token="t", api_base=api.url))
    transaction.ingest(repo, old, source_kind="civitai", source_ref="x")
    assert {f.path for f in repo.list_files(old.repo_id, "main")} == {"pinup.safetensors"}

    monkeypatch.setattr(civitai_source, "_build_extras", real)
    new = civitai_source.to_staged_snapshot(civitai_source.fetch(9, tmp_path / "new", token="t", api_base=api.url))
    assert transaction.ingest(repo, new, source_kind="civitai", source_ref="x").published
    assert {f.path for f in repo.list_files(old.repo_id, "main")} == {"README.md", "pinup.civitai.info", "pinup.preview.jpeg", "pinup.safetensors"}
    assert len(repo.list_revisions(old.repo_id)) == 2                                          # the old revision is still there
