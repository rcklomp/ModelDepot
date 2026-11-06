# ModelDepot -- rules for a session started in this repository

**What this is.** A self-hosted, Hugging Face-compatible repository for AI models and datasets (no Spaces), run in a Docker container on any computer with Docker (the main target is a small NAS: x86-64, 4 GB RAM,
an old kernel, Docker installed), with a browser GUI. Machines on the LAN set `HF_ENDPOINT` to it and `huggingface_hub`, `transformers`, `hf download`, vLLM, mlx_lm,
llama.cpp and Ollama fetch from it as if it were huggingface.co. Why: models and datasets stay available when the Hub is blocked, rate-limited or gone, and are
downloaded once per LAN instead of once per machine.

**Scope.** ModelDepot is the repository and its GUI, nothing else. Do not add code for a particular inference engine, GPU machine or model-runner management to it: those are
clients like any other machine. The name of the application lives in one place in the GUI (`APP_NAME` in `server/ui/app.js`, with the same text in `index.html`'s `<title>`).

**Layout.** `server/` the one app: `adapters/hf_adapter.py` (Hub read routes for models and datasets) and `adapters/hf_upload.py` (create repo, preupload, LFS, commit),
`hub/` (the GUI's JSON API `api.py`, the download queue `jobs.py` + `runner.py`, upstream search/picker `upstream.py`, `upload.py` (files in), `export.py` (files out: one revision as a streamed .zip, signed download links), `library.py`, `state.py`), `ui/` (the GUI: plain
JS and CSS, no build step), the core (`repository.py`, `storage.py`, `blobstore.py`, `manifests.py`, `locks.py`: content-addressed blobs, manifests that only ever gain files of their own commit, mutable refs, plain files).
`ingester/` downloads and imports (HF, Civitai, local, the `repo` CLI). `docs/` (start with ARCHITECTURE.md), `tests/` (unit, contract, `compat/` = the REAL huggingface_hub client against
a live server, `hub/` = the GUI API). The principles in the README (storage is the truth, blobs immutable, derived state rebuildable) are not negotiable.

**Deployment target.** Any computer with Docker, Intel/AMD or ARM (a NAS, a mini PC, a server, a laptop); a small NAS is the smallest machine it must fit on, not the only one. Never write instructions or scripts that assume one kind of machine. The host port defaults to **8090** (8000 is often taken). The image is built for linux/amd64 or linux/arm64
(`scripts/build-image.sh` builds, tests and saves it). On a Mac, Docker Desktop must be running to build or test the image.

**Rules for a session here.**
- Done = the tests are green AND, for anything a client sees, a probe with the REAL `huggingface_hub` client against a running instance (the unit tests
  once passed while `snapshot_download` was broken). Say what was run and what was not; "not run" is never green.
- The target is small: one uvicorn worker, no C extensions, no Node build step, nothing that needs more than a few hundred MB. Keep dependencies few.
- Never delete or rewrite a user's store (`MIRROR_ROOT`); anything that removes blobs must be safe against a download in progress.
- Credentials: never read, print, copy or write credential files, tokens or ssh keys. Push only with the identity you were given. Other agents or people may push here
  too: `git pull --ff-only` first, never force-push, never rebase published commits.
- A change lands on `main`; deploying it to a computer is a separate step (`docs/DEPLOYMENT.md`). Say that plainly instead of claiming a deploy.
- Small commits, one change each; code first, its doc in the same commit. Commit messages end with the attribution lines from the session's system reminder.
- A person who only uses the GUI must never need a terminal. Every way of getting something in or out has a button in the GUI (Upload; Download buttons and the .zip on a repository page); a command is the second way, not the only one. Before calling a GUI change done, click through it in a real browser, as someone who has never seen it.
- Instructions for people (README, `docs/`) start from nothing: say what to install, which folder to be in and how to check it, and test them from an empty folder.
  Do not assume what kind of computer they have either (a NAS, a Mac, a Linux server; Intel or ARM): write what applies to all of them, and give every difference (CPU type, `sudo`, folder paths) as a choice with a way to find out which one applies. A script prints only advice that is true for the choice that was made.

**This repository is public: no private details in it.** No host names, IP addresses, device models, user names, paths on a particular person's computer, and no wording that points at
a specific person or role, in code, comments, docs, tests or commit messages. Use placeholders such as `<depot-host>` and `<repository-address>`. Notes that need such details
belong in `CLAUDE.local.md`, which is not in git.
