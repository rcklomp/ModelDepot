"""Taking a repository out of the store as plain files: one file, or one revision as a .zip.

`hf download` keeps its own cache layout (hidden folders, files named by hash), which an app that wants "the model file" cannot use. The
GUI therefore offers ordinary downloads from the browser:

  * one file     the Hub-compatible route (`/<repo>/resolve/<commit>/<path>`), as a plain link;
  * a revision   `archive_response`: every file of it in one .zip, built while it is sent (nothing is written to disk; files are stored,
                 not compressed: model files do not shrink, and the CPU of a small server stays free).

A browser cannot send an `Authorization` header with a link, so a server that asks for a read token hands out short-lived signed links
instead (`make_ticket` / `read_ticket`): only someone who already presented the token can obtain one, a link is good for one file or
one archive and for ten minutes, and it is signed with a key derived from the admin token, so nothing is stored.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import urllib.parse
import zipfile
from datetime import datetime, timezone
from typing import Iterator

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from ..adapters.hf_adapter import _parse_range
from ..repository import FileNotFound, RepositoryCore, RepositoryNotFound, RevisionNotFound
from ..storage import public_repo_id

TICKET_SECONDS = 600
CHUNK = 1 << 20
_NO_DATE = (1980, 1, 1, 0, 0, 0)


class TicketError(ValueError):
    """The link is not valid (altered, expired or made by another server)."""


# ---- signed links --------------------------------------------------------------------------------------------------

def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(admin_token: str, body: str) -> str:
    key = hmac.new(admin_token.encode(), b"modeldepot/download-link/1", hashlib.sha256).digest()
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def make_ticket(admin_token: str, core_id: str, commit: str, path: str | None, *, now: float | None = None) -> str:
    """A link token for one file (`path`) or, with `path=None`, for the whole revision as a .zip."""
    body = _b64(json.dumps({"r": core_id, "c": commit, "p": path, "e": int((time.time() if now is None else now) + TICKET_SECONDS)},
                           separators=(",", ":")).encode())
    return f"{body}.{_sign(admin_token, body)}"


def read_ticket(admin_token: str, ticket: str, *, now: float | None = None) -> dict:
    """The {"r", "c", "p"} a valid ticket was made for. Raises TicketError."""
    body, _, sig = ticket.partition(".")
    if not body or not hmac.compare_digest(sig.encode(), _sign(admin_token, body).encode()):
        raise TicketError("this download link is not valid")
    try:
        data = json.loads(_unb64(body))
        expires = int(data["e"])
        out = {"r": str(data["r"]), "c": str(data["c"]), "p": data["p"] if data["p"] is None else str(data["p"])}
    except (ValueError, KeyError, TypeError):
        raise TicketError("this download link is not valid")
    if (time.time() if now is None else now) > expires:
        raise TicketError("this download link has expired: go back to the repository page and click Download again")
    return out


# ---- what the browser is told the file is called ---------------------------------------------------------------------

def disposition(name: str) -> str:
    """Content-Disposition: attachment, with a plain-ASCII name for old clients and the real (UTF-8) name for the rest."""
    plain = re.sub(r'[^A-Za-z0-9._ -]', "_", name) or "download"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}"


def last_segment(core_id: str) -> str:
    return public_repo_id(core_id).rsplit("/", 1)[-1] or "repository"


# ---- one file ----------------------------------------------------------------------------------------------------------

def file_response(repo: RepositoryCore, core_id: str, commit: str, path: str, request: Request) -> StreamingResponse:
    """The file as a download. Answers Range requests, so a browser can resume an interrupted download of a large file."""
    try:
        resolved = repo.get_file(core_id, commit, path)
        if not repo.blob_path(resolved.digest).is_file():
            raise FileNotFound(path)
    except (FileNotFound, RepositoryNotFound, RevisionNotFound):
        raise HTTPException(404, f"{path} is not in this repository")
    size, etag = resolved.size, f'"{resolved.digest}"'
    headers = {"Content-Disposition": disposition(path.rsplit("/", 1)[-1]), "Accept-Ranges": "bytes", "ETag": etag, "Cache-Control": "private, no-cache"}
    start, end, status = 0, size - 1, 200
    rng = request.headers.get("range")
    if rng and size and request.headers.get("if-range", etag) == etag:            # If-Range with another ETag: the file changed, send all of it
        start, end = _parse_range(rng, size)
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    headers["Content-Length"] = str(max(0, end - start + 1))

    def body() -> Iterator[bytes]:
        with repo.open_blob(resolved.digest) as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(CHUNK, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    return StreamingResponse(body(), status_code=status, headers=headers, media_type="application/octet-stream")


# ---- a revision as a .zip ------------------------------------------------------------------------------------------------

class _Pipe:
    """What zipfile writes to: it can tell its position but not seek, so zipfile uses data descriptors and never goes back.
    Whatever it writes is collected here and handed out by `iter_zip` straight away."""

    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.pos = 0

    def write(self, data) -> int:
        self.chunks.append(bytes(data))
        self.pos += len(data)
        return len(data)

    def tell(self) -> int:
        return self.pos

    def flush(self) -> None:
        pass

    def take(self) -> list[bytes]:
        out, self.chunks = self.chunks, []
        return out


def zip_date(when: str | None) -> tuple:
    """The time stamp the files get inside the zip: when the revision was stored (zip cannot say anything before 1980)."""
    try:
        d = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
        d = d.astimezone(timezone.utc) if d.tzinfo else d
        return d.timetuple()[:6] if d.year >= 1980 else _NO_DATE
    except (TypeError, ValueError):
        return _NO_DATE


def iter_zip(repo: RepositoryCore, entries: list, top: str, when: tuple) -> Iterator[bytes]:
    """The bytes of a zip with every entry (manifest FileEntry) stored under the folder `top`. Memory use is one chunk."""
    pipe = _Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for e in entries:
            info = zipfile.ZipInfo(f"{top}/{e.path}", date_time=when)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            info.file_size = e.size                    # known up front: zipfile switches to zip64 by itself for a file over 4 GB
            with zf.open(info, "w") as out, repo.open_blob(e.blob.split(":", 1)[1]) as src:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    yield from pipe.take()
            yield from pipe.take()
    yield from pipe.take()


def archive_response(repo: RepositoryCore, core_id: str, commit: str) -> StreamingResponse:
    """Every file of the revision as one .zip download. The files sit in a folder named after the repository, so opening the zip does
    not scatter them over the Downloads folder."""
    try:
        m = repo.get_manifest(core_id, commit)
    except (RepositoryNotFound, RevisionNotFound):
        raise HTTPException(404, "that revision is not in this repository")
    if not m.files:
        raise HTTPException(404, "this revision has no files")
    if any(e.path.startswith("/") or ".." in e.path.split("/") for e in m.files):
        raise HTTPException(409, "this revision has a file name that cannot go into a zip")
    missing = [e.path for e in m.files if not repo.blob_path(e.blob.split(":", 1)[1]).is_file()]
    if missing:
        raise HTTPException(409, f"{missing[0]} is missing from the store (run Check integrity on the Storage page)")
    top = last_segment(core_id)
    headers = {"Content-Disposition": disposition(top + ".zip"), "Cache-Control": "private, no-cache"}
    return StreamingResponse(iter_zip(repo, list(m.files), top, zip_date(m.revision.fetched_at)), media_type="application/zip", headers=headers)
