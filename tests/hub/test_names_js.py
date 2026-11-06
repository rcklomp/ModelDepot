"""The Upload page suggests a repository name from what the person picked (server/ui/names.js, run here with node).
The suggestion must always be a name the server accepts, or the page would offer something it then refuses."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from server.hub.upload import UploadError, validate_repo_name

NAMES_JS = Path(__file__).resolve().parents[2] / "server" / "ui" / "names.js"
NODE = shutil.which("node")


def _run(expr: str):
    """Evaluate a JS expression that uses idFrom, stem and suggestId; return it as Python data."""
    script = f"import {{ idFrom, stem, suggestId }} from {json.dumps(NAMES_JS.as_uri())}; console.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed: names.js is not tested")


@needs_node
@pytest.mark.parametrize("text,expected", [
    ("styleX", "styleX"),
    ("Balls Deep - Deeper Penetration", "Balls-Deep-Deeper-Penetration"),
    ("SDXL v1.0 (final)", "SDXL-v1.0-final"),
    ("  --weird..name--  ", "weird.name"),
    ("café déjà vu", "cafe-deja-vu"),
    (".hidden", "hidden"),
    ("a" * 150, "a" * 96),
    ("日本語", ""),
    ("", ""),
    ("___x", "x"),
    ("model.q4_k_m", "model.q4_k_m"),
])
def test_a_name_is_made_from_whatever_was_picked(text, expected):
    assert _run(f"idFrom({json.dumps(text)})") == expected


@needs_node
@pytest.mark.parametrize("name,expected", [
    ("Style X.safetensors", "Style X"), ("model.q4_k_m.gguf", "model.q4_k_m"), (".hidden", ".hidden"), ("README", "README"),
    ("archive.tar.gz", "archive.tar"), ("no extension here", "no extension here"), ("v1.2", "v1"),
])
def test_stem_drops_only_the_last_extension(name, expected):
    assert _run(f"stem({json.dumps(name)})") == expected


@needs_node
def test_the_suggestion_comes_from_the_folder_else_from_a_single_file():
    cases = [("", ["My Model.safetensors"]), ("", ["a.txt", "b.txt"]), ("Loras 2024", ["x/a.txt", "x/b.txt"]), ("", []), ("", ["dir/Only One.gguf"])]
    out = _run("[" + ",".join(f"suggestId({json.dumps(f)}, {json.dumps(p)})" for f, p in cases) + "]")
    assert out == ["My-Model", "", "Loras-2024", "", "Only-One"]


@needs_node
def test_every_suggestion_is_a_name_the_server_accepts():
    nasty = ["--", "..", "-.-", "a--b..c", "x" * 400, "é" * 120, "[brackets] (parens) {braces}", "🙂 smile", "tab\tand\nnewline", "ünï cödé v2.0 (FINAL).safetensors",
             "Balls Deep - Deeper Penetration -v1.0", "0", "_a", "-a", "a-", "a."]
    got = _run("[" + ",".join(f"idFrom({json.dumps(t)})" for t in nasty + [t + ".gguf" for t in nasty]) + "]")
    for text, name in zip(nasty + [t + ".gguf" for t in nasty], got):
        if not name:
            continue                                                           # nothing usable: the page suggests nothing
        try:
            validate_repo_name("local", name)
        except UploadError as exc:
            pytest.fail(f"{text!r} -> {name!r} is refused by the server: {exc}")
    assert any(got)                                                            # positive control: the loop did check something
