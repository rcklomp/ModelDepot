"""Civitai source adapter for the ingester.

Downloads a Civitai model version's file(s) into staging and captures
provenance. Civitai serves individual model files (single .safetensors /
.checkpoint), not archives. A token is REQUIRED for every download.

Contract (from developer.civitai.com REST reference):
  - Metadata: GET https://civitai.com/api/v1/model-versions/{versionId}
    Returns JSON including:
      files[]: { name, type, format, sizeKB, downloadUrl, hashes: {SHA256, ...} }
      model:   { name, type, nsfw, poi }
      trainedWords, baseModel, etc.
  - Download: GET https://civitai.com/api/download/models/{versionId}?type=...&format=...
    Auth: Authorization: Bearer <token> (or ?token=<token>).
    Returns 302 to a short-lived signed CDN URL — must follow redirects.

Design:
  - A Civitai model version becomes a repo in the store: 'civitai/{model_id}'.
  - The version id is the "commit" (Civitai has no git, so we synthesize a
    stable revision id from the version id + sha256 of the file manifest).
  - Files are stored under their original filenames and re-exposed through the
    SAME HF-shaped /resolve/ endpoint, so ComfyUI/A1111 (which just want a file
    URL) and HF clients both consume them from one mirror.
  - SHA-256 is recorded so files are recoverable from community SHA indexes if
    Civitai removes a model.
"""
from __future__ import annotations

import hashlib
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

API_BASE = "https://civitai.com"
# Every request must say who is asking. Civitai sits behind Cloudflare, which answers Python's default
# User-Agent ("Python-urllib/3.x") with 403 "error 1010: Access denied", also for a perfectly valid API key.
USER_AGENT = "modeldepot-ingester/1.0"


@dataclass(frozen=True)
class CivitaiFile:
    """One file within a Civitai model version, with provenance."""

    name: str                # filename, e.g. 'model.safetensors'
    type: str                # 'Model' | 'VAE' | 'Config' | ...
    format: str              # 'SafeTensor' | 'Checkpoint' | ...
    size_bytes: int
    download_url: str        # the per-file downloadUrl
    sha256: str | None       # upstream-provided SHA-256, if present
    local_path: Path         # where it landed in staging


@dataclass(frozen=True)
class CivitaiSnapshot:
    """The result of downloading a Civitai model version into staging."""

    model_id: int
    model_name: str
    version_id: int
    version_name: str
    base_model: str | None
    license_name: str | None
    staging_dir: Path
    files: list[CivitaiFile]
    # what ModelDepot adds to the model files (model card, Civitai's metadata, preview image): see civitai_card.py
    extra_files: list[CivitaiFile] = field(default_factory=list)


class CivitaiSourceError(Exception):
    pass


def fetch(version_id: int, staging_dir: Path, *, token: str,
          file_type: str | None = None, file_format: str | None = None,
          api_base: str = API_BASE) -> CivitaiSnapshot:
    """Download a Civitai model version's files into `staging_dir`.

    A token is required. If `file_type`/`file_format` are given, only the
    matching file(s) are downloaded; otherwise all files in the version are
    fetched.

    Returns a CivitaiSnapshot. Raises CivitaiSourceError on any failure.
    """
    if not token:
        raise CivitaiSourceError("a Civitai API token is required (CIVITAI_API_KEY)")

    # 1. Fetch version metadata.
    meta_url = f"{api_base}/api/v1/model-versions/{version_id}"
    try:
        meta = _get_json(meta_url, token=token)
    except urllib.error.HTTPError as exc:
        raise CivitaiSourceError(f"could not fetch version {version_id}: {_http_error_text(exc.code, _civitai_says(exc))}") from exc
    except Exception as exc:
        raise CivitaiSourceError(f"could not fetch version {version_id}: {exc}") from exc

    model = meta.get("model", {}) or {}
    model_id = meta.get("modelId") or 0
    files_meta = meta.get("files", []) or []
    if not files_meta:
        raise CivitaiSourceError(f"version {version_id} has no files")

    # 2. Select files matching type/format filters.
    selected = []
    for f in files_meta:
        if file_type and f.get("type") != file_type:
            continue
        if file_format and f.get("format") != file_format:
            continue
        selected.append(f)
    if not selected:
        raise CivitaiSourceError(
            f"no files in version {version_id} match type={file_type!r} format={file_format!r}"
        )

    # 3. Download each selected file, following the 302 to the CDN.
    staged: list[CivitaiFile] = []
    for f in selected:
        name = f.get("name") or f"file_{len(staged)}"
        # Build the download URL. Prefer the per-file downloadUrl from metadata;
        # fall back to the version download endpoint with type/format params.
        download_url = f.get("downloadUrl") or _version_download_url(
            version_id, api_base, f.get("type"), f.get("format"), token,
        )
        hashes = f.get("hashes", {}) or {}
        sha256 = hashes.get("SHA256") or hashes.get("sha256")
        size_bytes = int((f.get("sizeKB") or 0) * 1024)

        local_path = staging_dir / name
        local_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            _download_following_redirects(download_url, local_path, token=token)
        except urllib.error.HTTPError as exc:
            raise CivitaiSourceError(f"could not download {name} from {_host_of(download_url)}: {_http_error_text(exc.code, _civitai_says(exc))}") from exc
        except Exception as exc:
            # the host only: a fallback download URL carries the API key as ?token=
            raise CivitaiSourceError(f"could not download {name} from {_host_of(download_url)}: {exc}") from exc

        staged.append(CivitaiFile(
            name=name,
            type=f.get("type", "Model"),
            format=f.get("format", "Unknown"),
            size_bytes=size_bytes or local_path.stat().st_size,
            download_url=download_url,
            sha256=sha256.lower() if sha256 else None,
            local_path=local_path,
        ))

    extras = _build_extras(meta, model_id, version_id, staged, staging_dir, token=token, api_base=api_base)

    return CivitaiSnapshot(
        model_id=model_id,
        model_name=model.get("name", f"civitai-{model_id}"),
        version_id=version_id,
        version_name=meta.get("name", str(version_id)),
        base_model=meta.get("baseModel"),
        license_name=_license_for_base(meta.get("baseModel")),
        staging_dir=staging_dir,
        files=staged,
        extra_files=extras,
    )


_PREVIEW_MAX = 8 * 1024 * 1024
_IMAGE_TYPES = {"image/jpeg": ".jpeg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif", "image/avif": ".avif"}


def _fetch_preview(url: str | None) -> tuple[bytes, str] | None:
    """The preview image and its file extension, or None. Only Civitai's own hosts, at most 8 MB; no API key is sent."""
    if not url:
        return None
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not _is_civitai_host(parsed.hostname):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        ext = _IMAGE_TYPES.get((resp.headers.get("Content-Type") or "").split(";")[0].strip().lower())
        data = resp.read(_PREVIEW_MAX + 1)
    if not ext or not data or len(data) > _PREVIEW_MAX:
        return None
    return data, ext


def _build_extras(meta: dict, model_id: int, version_id: int, files: list[CivitaiFile], staging_dir: Path, *,
                  token: str, api_base: str) -> list[CivitaiFile]:
    """The model card, Civitai's metadata and the preview image for a version. Every part is optional: a failure here is logged
    and leaves the model files alone, it never fails the download."""
    from . import civitai_card as card

    extras: list[CivitaiFile] = []
    taken = {f.name for f in files}

    def add(name: str, data: bytes, fmt: str) -> None:
        if name in taken:
            return
        path = staging_dir / name
        path.write_bytes(data)
        extras.append(CivitaiFile(name=name, type="Metadata", format=fmt, size_bytes=len(data), download_url="",
                                  sha256=hashlib.sha256(data).hexdigest(), local_path=path))
        taken.add(name)

    try:                                                       # Civitai's own metadata, once per model file
        info = card.info_json(meta).encode("utf-8")
        for f in files:
            add(card.stem_of(f.name) + ".civitai.info", info, "JSON")
    except Exception as exc:                                   # noqa: BLE001
        log.warning("civitai version %s: no .civitai.info files (%s)", version_id, exc)

    preview_file = None
    try:                                                       # the preview image, stored under each model file's name
        got = _fetch_preview(card.preview_url(meta))
        if got and files:
            data, ext = got
            for f in files:
                add(f"{card.stem_of(f.name)}.preview{ext}", data, "Image")
            preview_file = f"{card.stem_of(files[0].name)}.preview{ext}"
    except Exception as exc:                                   # noqa: BLE001
        log.warning("civitai version %s: no preview image (%s)", version_id, exc)

    try:                                                       # the model card
        model: dict = {}
        if model_id:
            try:
                got_model = _get_json(f"{api_base}/api/v1/models/{model_id}", token=token)
                model = got_model if isinstance(got_model, dict) else {}
            except Exception as exc:                           # noqa: BLE001 - creator, tags and rights are then left out
                log.warning("civitai model %s: no model details for the card (%s)", model_id, exc)
        text = card.model_card(meta, model, [{"name": f.name, "type": f.type, "size": f.size_bytes, "sha256": f.sha256} for f in files],
                               civitai_source_url(model_id, version_id, api_base), preview_file)
        add("README.md", text.encode("utf-8"), "Markdown")
    except Exception as exc:                                   # noqa: BLE001
        log.warning("civitai version %s: no model card (%s)", version_id, exc)
    return extras


def synthesize_commit(version_id: int, files: list[CivitaiFile]) -> str:
    """Build a stable 40-hex 'commit' from the version id + file manifest.

    Civitai has no git revisions, so we synthesize one that's deterministic for
    a given (version, set-of-files). This serves as the immutable revision id in
    the store and is what gets echoed back as X-Repo-Commit.
    """
    h = hashlib.sha256()
    h.update(str(version_id).encode())
    for f in sorted(files, key=lambda x: x.name):
        h.update(f.name.encode())
        h.update((f.sha256 or "").encode())
    return h.hexdigest()[:40]


def repo_id_for(model_id: int, model_name: str) -> str:
    """Map a Civitai model to a store repo_id: 'civitai/<slug>'."""
    slug = _slugify(model_name) or str(model_id)
    return f"civitai/{slug}"


def to_staged_snapshot(snap: CivitaiSnapshot) -> "StagedSnapshot":
    """Adapt a CivitaiSnapshot into the source-agnostic StagedSnapshot shape
    that transaction.ingest consumes.

    The Civitai model becomes a repo 'civitai/<slug>'; the synthesized commit is
    deterministic per (version, files). Provenance is stored under metadata.civitai
    via the transaction layer's namespacing (we set etag to the sha256 where known
    so it round-trips through the HF adapter; Civitai-specific fields ride along
    in the CivitaiFile -> StagedFile mapping).
    """
    from .hf_source import StagedFile, StagedSnapshot

    all_files = list(snap.files) + list(snap.extra_files)
    commit = synthesize_commit(snap.version_id, all_files)
    rid = repo_id_for(snap.model_id, snap.model_name)

    staged_files = [
        StagedFile(
            path=f.name,
            local_path=f.local_path,
            size=f.size_bytes,
            etag=f.sha256 or "",      # echo the content sha256 as the etag
            sha256=f.sha256,          # verified against the downloaded bytes
        )
        for f in all_files
    ]
    return StagedSnapshot(
        repo_id=rid,
        revision_requested=str(snap.version_id),
        commit=commit,
        staging_dir=snap.staging_dir,
        files=staged_files,
    )


def civitai_source_url(model_id: int, version_id: int, base: str = API_BASE) -> str:
    return f"{base}/models/{model_id}?modelVersionId={version_id}"


# ---- internals -------------------------------------------------------

def _host_of(url: str) -> str:
    return urllib.parse.urlparse(url).hostname or "the server"


def _civitai_says(exc: urllib.error.HTTPError) -> str:
    """The message Civitai puts in the body of an error answer, for example 'The creator of this asset has disabled downloads on this file'."""
    try:
        msg = json.loads(exc.read().decode("utf-8", "replace")).get("message")
    except Exception:
        return ""
    return msg.strip()[:300] if isinstance(msg, str) else ""


def _http_error_text(code: int, said: str = "") -> str:
    """What to tell the user about an HTTP error from Civitai. Civitai's own words come first: a 401 is not always about the key."""
    if said:
        hint = " Check the API key under Settings." if code == 401 and "disabled" not in said.lower() else ""
        return f"Civitai answered HTTP {code}: {said}.{hint}".replace("..", ".")
    if code == 401:
        return "HTTP 401: Civitai did not accept the API key (check it under Settings)"
    if code == 403:
        return "HTTP 403: Civitai refused the request (its firewall, or this version needs permission the key does not have)"
    if code == 404:
        return "HTTP 404: Civitai has no such model version"
    return f"HTTP {code}"


def _get_json(url: str, *, token: str) -> dict:
    import json
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _version_download_url(version_id: int, api_base: str,
                          file_type: str | None, file_format: str | None,
                          token: str) -> str:
    params = {"token": token}
    if file_type:
        params["type"] = file_type
    if file_format:
        params["format"] = file_format
    return f"{api_base}/api/download/models/{version_id}?{urllib.parse.urlencode(params)}"


def _is_civitai_host(host: str | None) -> bool:
    """civitai.com and civitai.red are the same service (same accounts, same version ids); nothing else is."""
    host = (host or "").lower()
    return any(host == d or host.endswith("." + d) for d in ("civitai.com", "civitai.red"))


class _DropAuthOnOtherHost(urllib.request.HTTPRedirectHandler):
    """urllib copies EVERY request header to the redirect target, the Authorization header (the API key) included, whatever host that is.
    A signed CDN URL carries its own credentials and refuses a second one, so the header is dropped as soon as the target is not Civitai."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not _is_civitai_host(urllib.parse.urlparse(newurl).hostname):
            new.remove_header("Authorization")
        return new


def _download_following_redirects(url: str, dest: Path, *, token: str,
                                  chunk: int = 1 << 20) -> None:
    """Download `url` to `dest`, following Civitai's 302 to the CDN.

    The API key goes to Civitai's own hosts only; it is not passed on to the CDN host the redirect points at.
    """
    parsed = urllib.parse.urlparse(url)

    headers = {"User-Agent": USER_AGENT}
    if _is_civitai_host(parsed.hostname):
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_DropAuthOnOtherHost)
    with opener.open(req, timeout=120) as resp, open(dest, "wb") as out:
        while True:
            buf = resp.read(chunk)
            if not buf:
                break
            out.write(buf)


def _license_for_base(base_model: str | None) -> str | None:
    """Best-effort license hint from the base model. Civitai doesn't expose a
    clean license field per version; record the base model as a provenance hint."""
    if not base_model:
        return None
    return f"base:{base_model}"


def _slugify(name: str) -> str:
    import re
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name or "").strip("-")
    return slug[:60] or "model"
