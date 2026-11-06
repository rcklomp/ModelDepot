"""Taking files out of the store from the browser: one revision as a .zip, and signed links for servers that ask for a read token."""
from __future__ import annotations

import io
import time
import zipfile

import httpx

from server.hub import export
from tests.compat.conftest import COMMIT, FILES, stage_repo
from .conftest import ADMIN, Api


def _zip(resp) -> zipfile.ZipFile:
    assert resp.status_code == 200, resp.text
    return zipfile.ZipFile(io.BytesIO(resp.content))


def test_the_archive_is_a_zip_of_every_file_inside_a_folder_named_after_the_repository(hub):
    live, api = hub
    stage_repo(live.repo)
    r = api.get("/api/hub/archive", token=None, id="acme/tiny")                      # reads are open by default: a plain link works
    zf = _zip(r)
    assert zf.testzip() is None
    assert sorted(zf.namelist()) == sorted(f"tiny/{p}" for p in FILES)              # one folder: opening it does not scatter files
    for path, data in FILES.items():
        assert zf.read(f"tiny/{path}") == data
    assert r.headers["content-type"] == "application/zip"
    assert 'filename="tiny.zip"' in r.headers["content-disposition"] and r.headers["content-disposition"].startswith("attachment")
    assert "content-length" not in {k.lower() for k in r.headers}                    # built while it is sent
    assert zf.getinfo("tiny/config.json").date_time == (2026, 11, 4, 10, 0, 0)       # the day the revision was stored, not 1980


def test_the_archive_of_a_dataset_a_named_revision_and_odd_file_names(hub):
    live, api = hub
    old, new = "a" * 40, "b" * 40
    stage_repo(live.repo, "datasets/acme/ds", {"train.parquet": b"old" * 10, "naïve file (1).txt": b"x"}, commit=old)
    stage_repo(live.repo, "datasets/acme/ds", {"train.parquet": b"new" * 10}, commit=new)
    zf = _zip(api.get("/api/hub/archive", type="dataset", id="acme/ds"))                # the current revision
    assert zf.namelist() == ["ds/train.parquet"] and zf.read("ds/train.parquet") == b"new" * 10
    zf = _zip(api.get("/api/hub/archive", type="dataset", id="acme/ds", rev=old))       # an older one
    assert sorted(zf.namelist()) == ["ds/naïve file (1).txt", "ds/train.parquet"]
    assert zf.read("ds/train.parquet") == b"old" * 10


def test_a_file_over_the_zip_limit_gets_a_zip64_entry_that_still_opens(hub, monkeypatch):
    live, api = hub
    stage_repo(live.repo, "acme/big", {"m.bin": bytes(range(256)) * 40, "n.txt": b"hello"})
    control = _zip(api.get("/api/hub/archive", id="acme/big"))
    assert not any(i.extra for i in control.infolist())                                   # positive control: small files need no zip64
    monkeypatch.setattr("zipfile.ZIP64_LIMIT", 1000)                                       # a 10 KB file now counts as "over 4 GB"
    zf = _zip(api.get("/api/hub/archive", id="acme/big"))
    assert zf.testzip() is None
    assert any(i.extra for i in zf.infolist())
    assert zf.read("big/m.bin") == bytes(range(256)) * 40 and zf.read("big/n.txt") == b"hello"


def test_the_zip_is_built_in_pieces_not_in_memory(hub):
    live, _ = hub
    stage_repo(live.repo, "acme/m", {"a.bin": b"a" * (3 * export.CHUNK + 5), "b.bin": b"b" * 10})
    m = live.repo.get_manifest("acme/m", "main")
    pieces = list(export.iter_zip(live.repo, list(m.files), "m", (2026, 1, 1, 0, 0, 0)))
    assert len(pieces) > 4 and max(len(p) for p in pieces) <= export.CHUNK + 4096
    assert zipfile.ZipFile(io.BytesIO(b"".join(pieces))).testzip() is None


def test_nothing_to_archive_is_a_plain_404(hub):
    live, api = hub
    stage_repo(live.repo)
    assert api.get("/api/hub/archive", id="acme/missing").status_code == 404
    assert api.get("/api/hub/archive", id="acme/tiny", rev="f" * 40).status_code == 404
    assert api.get("/api/hub/archive", id="acme/tiny", rev="no-such-ref").status_code == 404
    from server.manifests import Manifest, RevisionInfo, SCHEMA_VERSION, Source
    live.repo.publish_revision(Manifest(schema_version=SCHEMA_VERSION, repo_id="acme/empty", source=Source(kind="local", ref="test"),
                                        revision=RevisionInfo(commit="e" * 40, fetched_at="2026-11-04T10:00:00+00:00"), files=[]))
    live.repo.update_reference("acme/empty", "main", "e" * 40)
    assert api.get("/api/hub/archive", id="acme/empty").status_code == 404


def test_the_filename_survives_non_ascii_names():
    d = export.disposition("modèle “v2”.safetensors")
    assert d.startswith("attachment; filename=\"mod_le _v2_.safetensors\"")
    assert "filename*=UTF-8''mod%C3%A8le%20%E2%80%9Cv2%E2%80%9D.safetensors" in d
    assert 'filename="a_b_c.txt"' in export.disposition('a"b\\c.txt')


# ---- signed links (a server with a read token) --------------------------------------------------------------------------

def _locked(make_live):
    live = make_live(admin_token=ADMIN, auth_token="readme")
    stage_repo(live.repo)
    return live, Api(live, token="readme")


def _ask(api, token="default", **query):
    """GET /api/hub/download-link (a query parameter is called `path`, which Api.get's own first argument is too)."""
    return httpx.get(api.live.url + "/api/hub/download-link", params={"type": "model", "id": "acme/tiny", **query}, headers=api._h(token), timeout=30)


def _link(api, **query):
    r = _ask(api, **query)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_locked_server_hands_out_a_link_that_works_without_a_header(make_live):
    live, api = _locked(make_live)
    assert api.get("/api/hub/archive", token=None, id="acme/tiny").status_code == 401                 # the link itself is not enough
    assert api.get("/api/hub/archive", token="wrong", id="acme/tiny").status_code == 401
    assert _ask(api, token=None).status_code == 401            # only with the token can one be had
    one = _link(api, path="onnx/model.onnx")
    assert one["name"] == "model.onnx" and one["url"].startswith("/api/hub/get/") and one["url"].endswith("/model.onnx")
    r = httpx.get(live.url + one["url"])                                                               # a browser: no Authorization header
    assert r.status_code == 200 and r.content == FILES["onnx/model.onnx"]
    assert 'filename="model.onnx"' in r.headers["content-disposition"]
    whole = _link(api)
    assert whole["name"] == "tiny.zip"
    zf = _zip(httpx.get(live.url + whole["url"]))
    assert zf.read("tiny/config.json") == FILES["config.json"]
    for secret in ("readme", ADMIN):                                                                     # no token in any link
        assert secret not in one["url"] + whole["url"]


def test_a_link_cannot_be_altered_reused_for_something_else_or_outlive_its_time(make_live):
    live, api = _locked(make_live)
    stage_repo(live.repo, "acme/other", {"x.txt": b"secret"}, commit="d" * 40)
    url = _link(api, path="config.json")["url"]
    head, ticket, name = url.rsplit("/", 2)
    body, sig = ticket.split(".")
    assert httpx.get(live.url + url).status_code == 200
    for bad in (f"{body}.{sig[:-1]}{'0' if sig[-1] != '0' else '1'}",                                    # signature changed
                f"{body[:-2]}AA.{sig}",                                                                    # body changed (another file, say)
                "garbage", "a.b", body + "."):
        r = httpx.get(f"{live.url}{head}/{bad}/{name}")
        assert r.status_code == 403, bad
    old = export.make_ticket(ADMIN, "acme/tiny", COMMIT, "config.json", now=time.time() - export.TICKET_SECONDS - 5)
    r = httpx.get(f"{live.url}{head}/{old}/config.json")
    assert r.status_code == 403 and "expired" in r.text
    foreign = export.make_ticket("another-servers-admin-token", "acme/tiny", COMMIT, "config.json")       # signed with another key
    assert httpx.get(f"{live.url}{head}/{foreign}/config.json").status_code == 403
    gone = export.make_ticket(ADMIN, "acme/tiny", COMMIT, "no-such-file")                                  # valid link, file not there
    assert httpx.get(f"{live.url}{head}/{gone}/x").status_code == 404
    assert _ask(api, path="no-such-file").status_code == 404
    assert _ask(api, id="acme/missing").status_code == 404


def test_a_linked_file_can_be_resumed_with_a_range_request(make_live):
    live, api = _locked(make_live)
    data = FILES["model.safetensors"]
    url = live.url + _link(api, path="model.safetensors")["url"]
    first = httpx.get(url)
    etag = first.headers["etag"]
    assert first.status_code == 200 and first.headers["accept-ranges"] == "bytes" and first.headers["content-length"] == str(len(data))
    part = httpx.get(url, headers={"Range": "bytes=1000-1999"})
    assert part.status_code == 206 and part.content == data[1000:2000]
    assert part.headers["content-range"] == f"bytes 1000-1999/{len(data)}" and part.headers["content-length"] == "1000"
    rest = httpx.get(url, headers={"Range": f"bytes={len(data) - 50}-", "If-Range": etag})                # what a browser sends to resume
    assert rest.status_code == 206 and rest.content == data[-50:]
    tail = httpx.get(url, headers={"Range": "bytes=-7"})
    assert tail.status_code == 206 and tail.content == data[-7:]
    changed = httpx.get(url, headers={"Range": "bytes=0-9", "If-Range": '"another"'})                      # the file is not the one it started with
    assert changed.status_code == 200 and changed.content == data
    assert httpx.get(url, headers={"Range": f"bytes={len(data) + 5}-"}).status_code == 416


def test_downloads_still_work_when_the_server_is_read_only(make_live):
    live = make_live(admin_token=ADMIN, read_only=True)
    stage_repo(live.repo)
    api = Api(live, token=None)
    assert _zip(api.get("/api/hub/archive", id="acme/tiny")).read("tiny/README.md") == FILES["README.md"]
    assert api.get(f"/acme/tiny/resolve/{COMMIT}/README.md", token=None).content == FILES["README.md"]


def test_a_link_to_something_deleted_since_is_a_404_not_a_crash(make_live):
    live, api = _locked(make_live)
    file_url, zip_url = _link(api, path="config.json")["url"], _link(api)["url"]
    assert httpx.get(live.url + file_url).status_code == 200
    live.repo.delete_repository("acme/tiny")
    assert httpx.get(live.url + file_url).status_code == 404
    assert httpx.get(live.url + zip_url).status_code == 404


def test_odd_repository_ids_and_revisions_are_a_404(hub):
    live, api = hub
    stage_repo(live.repo)
    for bad in ("", "../../etc", "..", "acme/../tiny", "/etc/passwd", "acme//tiny", "a" * 500):
        assert api.get("/api/hub/archive", id=bad).status_code == 404, bad
        assert api.get("/api/hub/download-link", id=bad).status_code == 404, bad
    for rev in ("../x", "..", "x" * 300):
        assert api.get("/api/hub/archive", id="acme/tiny", rev=rev).status_code == 404, rev


def test_a_client_that_hangs_up_halfway_leaves_the_server_working(hub):
    live, api = hub
    stage_repo(live.repo, "acme/m", {"a.bin": b"a" * (8 * export.CHUNK), "b.bin": b"b" * 10})
    for route in ("/api/hub/archive?id=acme/m", f"/acme/m/resolve/{COMMIT}/a.bin"):
        with httpx.stream("GET", live.url + route) as r:
            first = next(r.iter_bytes(65536))                                 # read a little, then drop the connection
            assert first
    time.sleep(0.3)
    assert _zip(api.get("/api/hub/archive", id="acme/m")).read("m/b.bin") == b"b" * 10
    assert api.get("/api/hub/status").status_code == 200
