"""What a Civitai download carries besides the model file: a model card, Civitai's own metadata and a preview image.

Civitai gives a model file nothing but a name. Apps and people want to know what it is (LoRA or checkpoint, which base model, which
trigger words), so every Civitai version is stored with:

  README.md                    the model card, built from Civitai's metadata (shown on the repository page)
  <name>.civitai.info          Civitai's version metadata as JSON (the convention image apps such as the A1111 / ComfyUI helpers read)
  <name>.preview.<ext>         one small preview image (the first image of the version, 450 px wide)

<name> is the model file's name without its last extension; every downloaded file gets its own pair, the preview is stored once.
Nothing here may break a download: the callers treat every function as optional.

Kept free of anything that changes from day to day (download counts, ratings), so downloading the same version twice gives the same files.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from html.parser import HTMLParser

MAX_DESCRIPTION = 20_000          # characters of converted description kept in the card
PREVIEW_WIDTH = 450


# ---- HTML (Civitai descriptions are HTML) -> Markdown --------------------------------------------------------------

# Emphasis markers are written as private-use characters first, so that a space just inside the tag (`<b> word</b>`, common in
# Civitai text) can be moved outside before they become ** and *: Markdown does not bold "** word**".
_BOLD_OPEN, _BOLD_CLOSE, _EM_OPEN, _EM_CLOSE = "\ue000", "\ue001", "\ue002", "\ue003"


def _emphasis(text: str) -> str:
    for o, c, mark in ((_BOLD_OPEN, _BOLD_CLOSE, "**"), (_EM_OPEN, _EM_CLOSE, "*")):
        text = re.sub(f"{o}(\\s+)", r"\1" + o, text)            # leading space moves in front of the marker
        text = re.sub(f"(\\s+){c}", c + r"\1", text)            # trailing space moves behind it
        text = re.sub(f"{o}{c}", "", text)                       # nothing was emphasised
        text = text.replace(o, mark).replace(c, mark)
    return text

class _ToMarkdown(HTMLParser):
    BLOCK = {"p", "div", "section", "article", "blockquote", "table", "tr", "ul", "ol", "header", "footer"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0                 # inside <script>/<style>
        self.pre = 0
        self.links: list[bool] = []   # one entry per open <a>: was the "[" written?

    def _block(self) -> None:
        self.out.append("\n\n")

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self._block()
        elif tag == "br":
            self.out.append("  \n")
        elif re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n\n### ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("strong", "b"):
            self.out.append(_BOLD_OPEN)
        elif tag in ("em", "i"):
            self.out.append(_EM_OPEN)
        elif tag == "code" and not self.pre:
            self.out.append("`")
        elif tag == "pre":
            self.pre += 1
            self.out.append("\n\n```\n")
        elif tag == "hr":
            self.out.append("\n\n---\n\n")
        elif tag == "a":
            ok = bool(re.match(r"https?://", (a.get("href") or "").strip(), re.I))
            self.links.append(ok)
            if ok:
                self._href = a["href"].strip()
                self.out.append("[")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK or re.fullmatch(r"h[1-6]", tag):
            self._block()
        elif tag in ("strong", "b"):
            self.out.append(_BOLD_CLOSE)
        elif tag in ("em", "i"):
            self.out.append(_EM_CLOSE)
        elif tag == "code" and not self.pre:
            self.out.append("`")
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self.out.append("\n```\n\n")
        elif tag == "a" and self.links:
            if self.links.pop():
                self.out.append(f"]({getattr(self, '_href', '')})")

    def handle_data(self, data):
        if self.skip:
            return
        data = re.sub("[\ue000-\ue003]", "", data)
        self.out.append(data if self.pre else re.sub(r"\s+", " ", data))


def html_to_markdown(html: str | None, limit: int = MAX_DESCRIPTION) -> str:
    """Plain Markdown from a Civitai description. Scripts, styles and images are dropped; only http(s) links survive."""
    if not html:
        return ""
    p = _ToMarkdown()
    try:
        p.feed(str(html))
        p.close()
    except Exception:                                   # noqa: BLE001 - broken markup: keep what was read
        pass
    text = _emphasis("".join(p.out))
    parts = text.split("```")                                       # spaces inside a code block are meant; everywhere else runs collapse
    text = "```".join(re.sub(r" {2,}", " ", part) if i % 2 == 0 else part for i, part in enumerate(parts))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit].rstrip()


# ---- the pieces ------------------------------------------------------------------------------------------------------

def stem_of(name: str) -> str:
    """'foo.safetensors' -> 'foo'; a name without an extension stays as it is."""
    return name.rsplit(".", 1)[0] if "." in name.strip(".") else name


def info_json(meta: dict) -> str:
    """Civitai's version metadata as JSON, without the counters that change daily."""
    keep = {k: v for k, v in meta.items() if k != "stats"}
    return json.dumps(keep, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def preview_url(meta: dict, width: int = PREVIEW_WIDTH) -> str | None:
    """The first image of the version, as a small copy (Civitai's CDN resizes with width=N in the path)."""
    for im in meta.get("images") or []:
        url = (im or {}).get("url")
        if url and (im.get("type") or "image") == "image":
            return re.sub(r"/original=true/", f"/width={width}/", url, count=1)
    return None


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _oneline(text) -> str:
    return " ".join(str(text).split())


def _yes_no(v) -> str:
    return "yes" if v else "no"


def _rights(model: dict) -> list[tuple[str, str]]:
    rows = []
    if "allowNoCredit" in model:
        rows.append(("Credit to the creator", "not required" if model["allowNoCredit"] else "required"))
    if "allowCommercialUse" in model:
        c = model["allowCommercialUse"]
        c = ", ".join(c) if isinstance(c, list) else (str(c) if c else "")
        rows.append(("Commercial use", c or "none"))
    if "allowDerivatives" in model:
        rows.append(("Merges and derivatives", _yes_no(model["allowDerivatives"])))
    if "allowDifferentLicense" in model:
        rows.append(("Different license on derivatives", _yes_no(model["allowDifferentLicense"])))
    return rows


def model_card(meta: dict, model: dict, files: list[dict], source_url: str, preview_file: str | None) -> str:
    """The README.md of a Civitai version. `meta` is the version, `model` the model it belongs to ({} when Civitai would not say),
    `files` the files stored with it as [{name, type, size, sha256}], `preview_file` the file name of the preview image or None."""
    vmodel = meta.get("model") or {}
    name = vmodel.get("name") or model.get("name") or f"Civitai version {meta.get('id', '')}"
    mtype = vmodel.get("type") or model.get("type") or ""
    words = [w.strip() for w in meta.get("trainedWords") or [] if isinstance(w, str) and w.strip().strip(",")]
    words = [w.strip().rstrip(",").strip() for w in words]

    tags = ["civitai"] + ([mtype.lower()] if mtype else []) + [t for t in (model.get("tags") or []) if isinstance(t, str)]
    out = ["---", "tags:"] + [f"- {json.dumps(t, ensure_ascii=False)}" for t in tags] + ["---", "", f"# {name}", ""]
    if preview_file:
        out += [f"![preview]({urllib.parse.quote(preview_file)})", ""]

    creator = (model.get("creator") or {}).get("username")
    rows = [("Civitai", f"[{source_url}]({source_url})"), ("Creator", creator), ("Type", mtype), ("Base model", meta.get("baseModel")),
            ("Version", meta.get("name")), ("Trigger words", ", ".join(f"`{w}`" for w in words) or None)]
    rows += _rights(model)
    out += [f"- **{k}:** {_oneline(v)}" for k, v in rows if v]
    out += [""]

    about = html_to_markdown(model.get("description"))
    if about:
        out += ["## About this model", "", about, ""]
    notes = html_to_markdown(meta.get("description"))
    if notes:
        out += ["## About this version", "", notes, ""]

    if files:
        out += ["## Files", "", "| File | Type | Size | SHA-256 |", "|---|---|---|---|"]
        out += [f"| {_cell(f['name'])} | {_cell(f.get('type') or '')} | {_size(f.get('size'))} | `{(f.get('sha256') or '')[:16]}` |" for f in files]
        out += [""]
    out += ["*This card was made by ModelDepot from the metadata Civitai published for this version. "
            "The Civitai page is the authority for the license and for any later change.*", ""]
    return "\n".join(out)


def _size(n) -> str:
    n = int(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n} B"
