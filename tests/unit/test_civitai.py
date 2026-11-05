"""Unit tests for the Civitai source adapter.

Network calls (_get_json, _download_following_redirects) are stubbed so the
tests are hermetic. The full fetch -> to_staged_snapshot -> ingest flow is
exercised with real on-disk files.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import threading
from pathlib import Path

import pytest

from ingester import civitai_source, transaction


def _fake_metadata(version_id: int, files: list[dict]) -> dict:
    return {
        "modelId": 12345,
        "name": f"v{version_id}",
        "baseModel": "SDXL 1.0",
        "model": {"name": "Test Checkpoint", "type": "Checkpoint", "nsfw": False, "poi": False},
        "files": files,
    }


def test_fetch_downloads_files_and_captures_provenance(tmp_path: Path, monkeypatch):
    payload = b"safetensors weights here"
    sha = hashlib.sha256(payload).hexdigest()

    meta = _fake_metadata(987, [
        {"name": "model.safetensors", "type": "Model", "format": "SafeTensor",
         "sizeKB": len(payload) / 1024, "downloadUrl": "https://civitai.com/api/download/models/987",
         "hashes": {"SHA256": sha}},
    ])

    monkeypatch.setattr(civitai_source, "_get_json", lambda url, token=None: meta)
    monkeypatch.setattr(civitai_source, "_download_following_redirects",
                        lambda url, dest, token=None: dest.write_bytes(payload))

    staging = tmp_path / "stage"
    snap = civitai_source.fetch(987, staging, token="fake-token")

    assert snap.model_id == 12345
    assert snap.model_name == "Test Checkpoint"
    assert len(snap.files) == 1
    f = snap.files[0]
    assert f.name == "model.safetensors"
    assert f.sha256 == sha
    assert f.local_path.read_bytes() == payload
    assert f.size_bytes == len(payload)


def test_fetch_filters_by_type_and_format(tmp_path: Path, monkeypatch):
    meta = _fake_metadata(1, [
        {"name": "model.safetensors", "type": "Model", "format": "SafeTensor",
         "sizeKB": 1, "downloadUrl": "u1", "hashes": {}},
        {"name": "config.yaml", "type": "Config", "format": "Other",
         "sizeKB": 1, "downloadUrl": "u2", "hashes": {}},
    ])
    monkeypatch.setattr(civitai_source, "_get_json", lambda url, token=None: meta)
    monkeypatch.setattr(civitai_source, "_download_following_redirects",
                        lambda url, dest, token=None: dest.write_bytes(b"x"))

    snap = civitai_source.fetch(1, tmp_path / "s", token="t",
                                file_type="Model", file_format="SafeTensor")
    assert len(snap.files) == 1
    assert snap.files[0].name == "model.safetensors"


def test_fetch_requires_token(tmp_path: Path):
    with pytest.raises(civitai_source.CivitaiSourceError):
        civitai_source.fetch(1, tmp_path / "s", token="")


def test_fetch_raises_on_no_files(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(civitai_source, "_get_json",
                        lambda url, token=None: {"modelId": 1, "files": []})
    with pytest.raises(civitai_source.CivitaiSourceError):
        civitai_source.fetch(1, tmp_path / "s", token="t")


def test_synthesize_commit_is_deterministic(tmp_path: Path):
    f1 = civitai_source.CivitaiFile("a.safetensors", "Model", "SafeTensor", 100,
                                    "u", "a" * 64, tmp_path / "a")
    f2 = civitai_source.CivitaiFile("b.safetensors", "Model", "SafeTensor", 100,
                                    "u", "b" * 64, tmp_path / "b")
    c1 = civitai_source.synthesize_commit(42, [f1, f2])
    c2 = civitai_source.synthesize_commit(42, [f2, f1])  # order-insensitive
    assert c1 == c2
    assert len(c1) == 40


def test_to_staged_snapshot_adapts_for_transaction(tmp_path: Path):
    payload = b"data"
    sha = hashlib.sha256(payload).hexdigest()
    local = tmp_path / "m.safetensors"; local.write_bytes(payload)
    snap = civitai_source.CivitaiSnapshot(
        model_id=99, model_name="My Model!", version_id=5, version_name="v5",
        base_model="SD 1.5", license_name="base:SD 1.5", staging_dir=tmp_path,
        files=[civitai_source.CivitaiFile(
            name="m.safetensors", type="Model", format="SafeTensor",
            size_bytes=len(payload), download_url="u", sha256=sha, local_path=local)],
    )
    staged = civitai_source.to_staged_snapshot(snap)

    assert staged.repo_id == "civitai/My-Model"  # slugified
    assert len(staged.commit) == 40
    assert staged.files[0].path == "m.safetensors"
    assert staged.files[0].sha256 == sha
    assert staged.files[0].etag == sha  # sha256 echoed as etag


def test_full_civitai_ingest_publishes_and_serves_via_resolve(
    repo, tmp_path: Path, monkeypatch
):
    """End-to-end: fetch (stubbed) -> ingest -> served at /resolve."""
    from server import manifests

    payload = b"civitai model bytes" * 100
    sha = hashlib.sha256(payload).hexdigest()
    meta = _fake_metadata(777, [
        {"name": "ckpt.safetensors", "type": "Model", "format": "SafeTensor",
         "sizeKB": len(payload) / 1024, "downloadUrl": "https://civitai.com/dl/777",
         "hashes": {"SHA256": sha}},
    ])
    monkeypatch.setattr(civitai_source, "_get_json", lambda url, token=None: meta)
    monkeypatch.setattr(civitai_source, "_download_following_redirects",
                        lambda url, dest, token=None: dest.write_bytes(payload))

    staging = tmp_path / "civ-stage"
    snap = civitai_source.fetch(777, staging, token="t")
    staged = civitai_source.to_staged_snapshot(snap)
    result = transaction.ingest(repo, staged, source_kind="civitai",
                                source_ref="https://civitai.com/models/12345?modelVersionId=777")
    assert result.published

    # The Civitai model is now resolvable via the same /resolve/ path an HF
    # client or ComfyUI would use.
    rid = staged.repo_id
    files = repo.list_files(rid, "main")
    # the model file, plus what ModelDepot adds: the model card and Civitai's metadata (no preview: this version lists no images)
    assert sorted(f.path for f in files) == ["README.md", "ckpt.civitai.info", "ckpt.safetensors"]

    resolved = repo.get_file(rid, "main", "ckpt.safetensors")
    assert resolved.digest == sha  # content-addressed by the real sha256
    with repo.open_blob(resolved.digest) as f:
        assert f.read() == payload


# ---- the real HTTP code, against local servers (the tests above stub it out, which hid two defects) ----

class _Server:
    """A tiny HTTP server on 127.0.0.1 that records the headers of every request and answers with `handler(path, headers)`."""

    def __init__(self, handler):
        self.seen: list[dict] = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append({"path": self.path, **{k.lower(): v for k, v in self.headers.items()}})
                code, headers, body = handler(self.path, self.headers)
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def servers():
    made: list[_Server] = []

    def make(handler):
        srv = _Server(handler)
        made.append(srv)
        return srv

    yield make
    for srv in made:
        srv.close()


def _cloudflare_like(body: bytes):
    """Answers 403 'error 1010' to Python's default User-Agent, the way Civitai's firewall does, and `body` to everyone else."""
    def handler(path, headers):
        if (headers.get("User-Agent") or "").startswith("Python-urllib"):
            return 403, {"Content-Type": "application/json"}, b'{"title":"Error 1010: Access denied"}'
        return 200, {"Content-Type": "application/json"}, body
    return handler


def test_the_metadata_request_names_itself_so_civitais_firewall_lets_it_through(servers):
    srv = servers(_cloudflare_like(json.dumps({"modelId": 1}).encode()))
    assert civitai_source._get_json(srv.url + "/api/v1/model-versions/3166814", token="t") == {"modelId": 1}
    assert srv.seen[0]["user-agent"] == civitai_source.USER_AGENT


def test_a_whole_fetch_works_against_a_server_that_refuses_the_default_user_agent(servers, tmp_path: Path):
    payload = b"lora weights"
    cdn = servers(_cloudflare_like(payload))

    def api(path, headers):
        if (headers.get("User-Agent") or "").startswith("Python-urllib"):
            return 403, {}, b"{}"
        if path.startswith("/api/v1/model-versions/"):
            meta = _fake_metadata(5, [{"name": "l.safetensors", "type": "Model", "format": "SafeTensor", "sizeKB": 1,
                                       "downloadUrl": f"http://{headers['Host']}/api/download/models/5",
                                       "hashes": {"SHA256": hashlib.sha256(payload).hexdigest()}}])
            return 200, {"Content-Type": "application/json"}, json.dumps(meta).encode()
        return 302, {"Location": cdn.url.replace("127.0.0.1", "localhost") + "/file"}, b""

    srv = servers(api)
    snap = civitai_source.fetch(5, tmp_path / "s", token="t", api_base=srv.url)
    assert snap.files[0].local_path.read_bytes() == payload


def test_a_403_from_civitai_is_explained(servers, tmp_path: Path):
    srv = servers(lambda path, headers: (403, {}, b"{}"))
    with pytest.raises(civitai_source.CivitaiSourceError) as e:
        civitai_source.fetch(5, tmp_path / "s", token="t", api_base=srv.url)
    assert "HTTP 403" in str(e.value) and "firewall" in str(e.value)


def test_the_api_key_is_not_passed_on_to_the_host_a_redirect_points_at(servers, tmp_path: Path, monkeypatch):
    """urllib copies the Authorization header to a redirect target; the key must stay with civitai.com."""
    cdn = servers(lambda path, headers: (200, {}, b"bytes"))
    start = servers(lambda path, headers: (302, {"Location": cdn.url.replace("127.0.0.1", "localhost") + "/signed"}, b""))
    monkeypatch.setattr(civitai_source, "_is_civitai_host", lambda host: host == "127.0.0.1")   # the first server stands in for civitai.com

    dest = tmp_path / "f"
    civitai_source._download_following_redirects(start.url + "/api/download/models/1", dest, token="SECRET-KEY")

    assert dest.read_bytes() == b"bytes"
    assert start.seen[0]["authorization"] == "Bearer SECRET-KEY"      # civitai.com still gets it
    assert "authorization" not in cdn.seen[0]                         # the CDN does not
    assert cdn.seen[0]["user-agent"] == civitai_source.USER_AGENT


def test_only_civitai_hosts_count_as_civitai():
    ok = civitai_source._is_civitai_host
    assert ok("civitai.com") and ok("www.civitai.com") and ok("CIVITAI.COM")
    assert ok("civitai.red") and ok("www.civitai.red")
    assert not ok("civitai.com.evil.example") and not ok("civitai.red.evil.example") and not ok("notcivitai.com") and not ok("") and not ok(None)


def test_the_api_key_stays_when_a_redirect_goes_from_one_civitai_site_to_the_other(servers, tmp_path: Path, monkeypatch):
    other_site = servers(lambda path, headers: (200, {}, b"bytes"))
    start = servers(lambda path, headers: (302, {"Location": other_site.url.replace("127.0.0.1", "localhost") + "/api/download/models/1"}, b""))
    monkeypatch.setattr(civitai_source, "_is_civitai_host", lambda host: host in ("127.0.0.1", "localhost"))   # both stand in for a Civitai site

    civitai_source._download_following_redirects(start.url + "/api/download/models/1", tmp_path / "f", token="SECRET-KEY")

    assert other_site.seen[0]["authorization"] == "Bearer SECRET-KEY"


def test_the_source_url_names_the_site_the_model_came_from():
    assert civitai_source.civitai_source_url(7, 9) == "https://civitai.com/models/7?modelVersionId=9"
    assert civitai_source.civitai_source_url(7, 9, "https://civitai.red") == "https://civitai.red/models/7?modelVersionId=9"


def test_a_refused_download_is_explained_too(servers, tmp_path: Path):
    def api(path, headers):
        if path.startswith("/api/v1/model-versions/"):
            meta = _fake_metadata(5, [{"name": "l.safetensors", "type": "Model", "format": "SafeTensor", "sizeKB": 1,
                                       "downloadUrl": f"http://{headers['Host']}/api/download/models/5", "hashes": {}}])
            return 200, {"Content-Type": "application/json"}, json.dumps(meta).encode()
        return 401, {}, b"{}"
    srv = servers(api)
    with pytest.raises(civitai_source.CivitaiSourceError) as e:
        civitai_source.fetch(5, tmp_path / "s", token="t", api_base=srv.url)
    assert "HTTP 401" in str(e.value) and "API key" in str(e.value)


def _download_refused_with(servers, tmp_path: Path, message: str):
    def api(path, headers):
        if path.startswith("/api/v1/model-versions/"):
            meta = _fake_metadata(5, [{"name": "l.zip", "type": "Training Data", "format": "Other", "sizeKB": 1,
                                       "downloadUrl": f"http://{headers['Host']}/api/download/models/5", "hashes": {}}])
            return 200, {"Content-Type": "application/json"}, json.dumps(meta).encode()
        return 401, {"Content-Type": "application/json"}, json.dumps({"error": "Unauthorized", "message": message}).encode()
    srv = servers(api)
    with pytest.raises(civitai_source.CivitaiSourceError) as e:
        civitai_source.fetch(5, tmp_path / "s", token="t", api_base=srv.url)
    return str(e.value)


def test_a_401_because_the_creator_disabled_downloads_does_not_blame_the_key(servers, tmp_path: Path):
    text = _download_refused_with(servers, tmp_path, "The creator of this asset has disabled downloads on this file")
    assert "The creator of this asset has disabled downloads on this file" in text
    assert "API key" not in text


def test_a_401_because_a_login_is_needed_points_at_the_key(servers, tmp_path: Path):
    text = _download_refused_with(servers, tmp_path, "The creator of this asset requires you to be logged in to download it")
    assert "requires you to be logged in" in text and "API key" in text
    assert ".." not in text


def test_a_failed_download_names_the_host_and_never_prints_the_api_key(servers, tmp_path: Path):
    def api(path, headers):
        if path.startswith("/api/v1/model-versions/"):
            meta = _fake_metadata(5, [{"name": "l.zip", "type": "Model", "format": "Other", "sizeKB": 1, "hashes": {}}])   # no downloadUrl: the fallback URL carries ?token=
            return 200, {"Content-Type": "application/json"}, json.dumps(meta).encode()
        return 500, {}, b"{}"
    srv = servers(api)
    with pytest.raises(civitai_source.CivitaiSourceError) as e:
        civitai_source.fetch(5, tmp_path / "s", token="SECRET-KEY", api_base=srv.url)
    assert "127.0.0.1" in str(e.value) and "SECRET-KEY" not in str(e.value)


def test_a_connection_failure_does_not_print_a_download_url_with_the_key_in_it(servers, tmp_path: Path):
    def api(path, headers):
        meta = _fake_metadata(5, [{"name": "l.zip", "type": "Model", "format": "Other", "sizeKB": 1, "hashes": {},
                                   "downloadUrl": "http://127.0.0.1:1/api/download/models/5?token=SECRET-KEY"}])      # nothing listens on port 1
        return 200, {"Content-Type": "application/json"}, json.dumps(meta).encode()
    srv = servers(api)
    with pytest.raises(civitai_source.CivitaiSourceError) as e:
        civitai_source.fetch(5, tmp_path / "s", token="t", api_base=srv.url)
    assert "127.0.0.1" in str(e.value) and "SECRET-KEY" not in str(e.value)
