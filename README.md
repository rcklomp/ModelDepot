# ModelDepot

Your own **Hugging Face for the LAN**: a repository for AI **models and datasets** that runs in one Docker container on any computer with Docker (a NAS, a mini PC, a server, a laptop), with a browser GUI.
Machines on your network point `HF_ENDPOINT` at it, and `hf download`, `transformers`, `datasets`, vLLM, mlx_lm, llama.cpp and Ollama fetch from it as if it were
huggingface.co. (No Spaces: they are apps, not files.)

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
hf download Qwen/Qwen3-0.6B
```

## Why

- Download a model **once** for the whole household instead of once per machine.
- If Hugging Face is blocked, rate-limited or a model is taken down, what you already stored keeps working.
- Plain files on storage you own (a NAS volume, a disk in a PC): back it up or move it with `rsync`.

## What you get

- **A browser GUI** on the same port: browse the library, read a model's README and files, search Hugging Face, Civitai and Civitai.red, pick exactly the quant or files you want (with sizes),
  watch downloads with progress, pause and resume, see and free disk space, and copy ready-made connection lines for any machine.
- **A download queue that is safe for big files:** one at a time, optional night-time window, resumes after a drop or a restart, refuses what will not fit, checks every file's sha256.
- **Civitai models come with their information:** next to the model file ModelDepot stores a model card (`README.md`: type, base model, trigger words, creator, usage rights, shown on the repository page), Civitai's own metadata (`<name>.civitai.info`) and a small preview image (`<name>.preview.jpeg`). `hf download civitai/<name>` brings them all. Models downloaded before version 0.4.0 get them when you download the same version again.
- **"Wanted":** when a machine asks for a model the library lacks, it shows up with a one-click Download.
- **Models and datasets**, including the legacy short names (`gpt2`, `squad`). Tested with the real `huggingface_hub`, `hf download --repo-type dataset` and `datasets.load_dataset`.
- **Take files out without a terminal:** every file on a repository page has a Download button, and *Download all as .zip* gives the whole revision (built while it is sent, so it needs no extra disk space; a model over 4 GB is fine). That is the way to get a model into an app that asks you for a file (Draw Things, ComfyUI, LM Studio and the like): download it, then import it in the app from disk. In a terminal, `hf download <repo> --local-dir <folder>` does the same.
- **Publish your own:** push your fine-tunes and datasets with the normal tools (`hf upload`, `HfApi.upload_folder`, `HF_TOKEN=<admin token>`) or pick or drop files or a folder on the GUI's Upload page, which suggests the repository name from what you picked. Each upload is one new revision; old revisions keep serving their bytes.
- **Safe by construction:** blobs are stored by sha256 and never change; garbage collection and delete can never remove the files of a running download; writes are fsync'd.

## Run it (any computer with Docker)

```bash
git clone <repository-address> && cd ModelDepot
docker compose up -d --build        # optional first: cp .env.example .env, and set DATA_DIR / PORT in it
```

Open `http://localhost:8090` (from another computer: `http://<depot-host>:8090`, the address of the computer it runs on). The first admin action asks for the admin token the server made on its first start; show it on the computer that runs ModelDepot with `docker exec modeldepot cat /data/config/admin-token`. Full walkthrough, backup and
troubleshooting: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md). It runs on Intel/AMD (`linux/amd64`) and ARM (`linux/arm64`) computers; `scripts/build-image.sh` builds the image for either, tests it and saves it as one file you can copy to another computer.

## Develop

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"
pytest                                   # unit, contract, real-client compatibility and GUI-API tests
MIRROR_ROOT=./data uvicorn server.main:app --reload
```

Command line (inside the container: `docker exec modeldepot repo ...`): `repo ingest-hf <id> [--type dataset] [--allow GLOB]`, `ingest-civitai [--site civitai.red]`, `ingest-local <id> <folder>` (copies; `--move` moves instead), `list`, `verify`, `gc`.

## Not supported

Branches, pull requests and private repositories (an upload is one new revision of `main`); resumable uploads of one huge file (one PUT per file); transparent pull-through caching; Spaces never. Details: `docs/API_COMPATIBILITY.md`.

## Map

`server/` the app (`adapters/hf_adapter.py` Hub routes, `hub/` the GUI's API, jobs and runner, `ui/` the GUI) - `ingester/` downloads and imports - `docs/` (start with
`ARCHITECTURE.md`, `API_COMPATIBILITY.md`, `GUI-API.md`) - `tests/`.
