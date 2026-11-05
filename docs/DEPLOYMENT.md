# Deployment (any computer with Docker: a NAS, a mini PC, a server, a laptop)

The whole application is **one container on one port**: the Hugging Face-compatible API that your AI tools use, the browser GUI, and
the download worker. Everything worth keeping lives in **one folder** that you mount into the container (`/data`): the models and
datasets, the download queue, your settings and the admin token. Move or back up that folder and you have moved the application.

ModelDepot runs on any computer that runs Docker, on an Intel/AMD CPU (`linux/amd64`) or an ARM CPU (`linux/arm64`): a NAS, a mini PC, a server, a Mac, a laptop.
It is light enough for a small NAS (a pure-Python process, no database, no Node). Notes for a Synology NAS are at the end of this page.

## 0. Upgrading from version 0.1.x

Version 0.1.x ran as a package with its own Python, on **port 8010** (the Hugging Face API only: no GUI, no datasets, no uploads) and **port 8011** (an early management
console that listed jobs and inventory on the LAN without a token). This version replaces both. To move over:

1. Stop the package (both ports), then **copy its data folder** (`rsync -a --partial <old folder>/ <new data folder>/`) and keep the old one until you have checked the new one.
2. Set `DATA_DIR` in `.env` to the copy and start the container (section 1). **The address stays http://\<depot-host\>:8090** (README, `.env.example`, everything below). Only if
   machines really use `HF_ENDPOINT=http://<depot-host>:8010`, also publish the old port next to it, so nothing has to change on them: create `docker-compose.yml`'s sibling
   `docker-compose.override.yml` with `services: { modeldepot: { ports: ["8010:8000"] } }` (Compose adds it to the 8090 mapping), then `docker compose up -d`. Do not replace 8090 by 8010.
3. Everything in the old store shows up in the library. No existing file is changed. New next to the old files: `.store-id`, `config/`, `jobs/`, `datasets/`.

Repos that version imported with `repo ingest-local` gave **wrong files** to `snapshot_download` (every file of the repo came back with the same bytes, because they all
carried one ETag). This version serves them correctly with no change to the store; clients that downloaded them earlier should delete their cached copy of those repos.

## 1. Install it

**What you need:** a computer that will run ModelDepot (the "depot computer") with Docker on it: Docker Desktop on a Mac or Windows PC, Docker Engine on Linux, Container Manager on a Synology. Git, to download the code, on the computer where you build the image. An internet connection for the build (Docker Hub and PyPI).
`<depot-host>` in this page means the address of the depot computer: its name or IP address (`localhost` when you are on that computer itself). Pick one way:

- **A. Build and run on the same computer.** The simplest.
- **B. Build the image on one computer and run it on another.** For a depot computer that has no Git or build tools, is very slow, or is not yours to install things on.

Both start from nothing: follow the steps in order, in a Terminal window, and type each command exactly as written.

### A. Build and run on the same computer

1. **Make sure Docker is running.** It is ready when this prints a line that starts with `Server:` (it takes 1-2 minutes after starting; until then every `docker` command fails):
   ```bash
   docker info
   ```
2. **Download the code.** `<repository-address>` is the address you found this project at (the repository's web page shows it under "Clone"). The command creates a new folder named after the repository (`ModelDepot`) inside the folder your Terminal is in now (a new Terminal window starts in your home folder; that is fine). Then go into the new folder and check that you are in the right place:
   ```bash
   git clone <repository-address>
   cd ModelDepot
   ls Dockerfile
   ```
   The last command must print `Dockerfile`. **Every command from here on is typed inside this `ModelDepot` folder.** If `git clone` ends with `Could not resolve host`, your computer cannot look up that server's name: use the server's IP address in the same place.
3. **Optional: choose where the data goes.** Without this step ModelDepot keeps its data in the folder `data` inside `ModelDepot` and uses port 8090. To choose a folder (it must exist) or another port:
   ```bash
   cp .env.example .env
   ```
   then open `.env` in a text editor and set `DATA_DIR` (and `PORT`).
4. **Build and start it** (the first time takes a few minutes):
   ```bash
   docker compose up -d --build
   ```
   If Docker answers that `compose` is not a command, you have the older tool: type `docker-compose up -d --build`. If it says `permission denied`, put `sudo` in front.
5. **Check it:** open **http://localhost:8090** in a browser (from another computer: `http://<depot-host>:8090`). The footer (bottom right) shows `Version <version>`.

### B. Build the image on one computer, run it on another

1. **Make sure Docker is running** on the computer where you build (as A, step 1). On a Mac you can skip this: the build script starts Docker Desktop itself if needed and waits for it.
2. **Download the code** on that computer (as A, step 2).
3. **Build the image.** The image is made for one CPU type, so say what the depot computer has. On the depot computer, `uname -m` prints `x86_64` for an Intel/AMD CPU (most PCs, servers and NAS models, and Intel Macs) and `aarch64` or `arm64` for an ARM CPU (Apple-silicon Macs, Raspberry Pi, some NAS models):
   ```bash
   scripts/build-image.sh linux/amd64     # depot computer: Intel/AMD
   scripts/build-image.sh linux/arm64     # depot computer: ARM
   scripts/build-image.sh                 # depot computer: the same CPU type as this computer
   ```
   The script checks your computer first, starts Docker Desktop if it is a Mac and Docker is not running, and stops with a plain sentence when something is missing (no disk space, Docker not installed). Then it builds the image, **starts it once and asks it which version it is**, and saves it as `dist/modeldepot-<version>.tar.gz` (about 55 MB). Building for a different CPU type than the build computer has (for example amd64 on an Apple-silicon Mac) runs under emulation and can take 5-15 minutes the first time; it looks stuck at `pip install`, it is not. At the end the script prints the commands for the next steps with the real file name filled in.
4. **Copy it to the depot computer:** put `dist/modeldepot-<version>.tar.gz` and `docker-compose.yml` (and `.env`, if you made one from `.env.example` as in A, step 3) in one new folder there. Any way of copying works (USB disk, file share); over ssh it is, with `<user>` the name you log in with on the depot computer and `<folder>` the new folder:
   ```bash
   scp dist/modeldepot-<version>.tar.gz docker-compose.yml <user>@<depot-host>:<folder>/
   ```
5. **Load and start it**, in that folder on the depot computer:
   ```bash
   docker load < modeldepot-<version>.tar.gz
   docker compose up -d
   ```
   Older Docker installs have `docker-compose` (with a dash) instead of `docker compose`. If Docker says `permission denied`, put `sudo` in front of both commands.
6. **Check it:** open **http://\<depot-host\>:8090**. The footer (bottom right) shows `Version <version>`.

**If something goes wrong**

| What you see | What it means | What to do |
|---|---|---|
| `ERROR: failed to build: failed to solve: failed to read dockerfile: open Dockerfile: no such file or directory`, or `ls Dockerfile` says "No such file" | the Terminal is not in the `ModelDepot` folder; the dot at the end of a `docker build ... .` command means "this folder" | `cd` into the folder that `git clone` created (A, step 2), then try again |
| `docker: command not found` | Docker is not installed | Install Docker (Docker Desktop on a Mac or Windows PC), start it |
| `Cannot connect to the Docker daemon` | Docker is not running, or still starting | Start it and wait until `docker info` shows `Server:` |
| `permission denied` talking to Docker (Linux, Synology) | your user may not use Docker | put `sudo` in front, or add your user to the `docker` group |
| Docker Desktop is open but the daemon never answers | its virtual machine did not start | Quit Docker Desktop completely (menu bar whale > Quit) and open it again |
| `exec format error` or `qemu: uncaught target signal` (Apple chip, building `linux/amd64`) | the emulation is not working | Docker Desktop > Settings > General > turn on "Use Rosetta for x86_64/amd64 emulation", Apply, build again |
| `exec format error` when the container starts on the depot computer | the image was built for the other CPU type | check `uname -m` there and build again for the right one (B, step 3) |
| `could not resolve host`, timeouts, TLS errors | no internet, a VPN or a proxy in the way; for `git clone`: your computer cannot look up the server's name | Try without the VPN; the build needs Docker Hub and PyPI; for `git clone` use the server's IP address instead of its name |
| `no space left on device` | Docker's disk is full | `docker system prune` (removes unused images), or raise the disk size in Docker Desktop > Settings > Resources |
| Very slow at `pip install` | normal when building for another CPU type (emulation) | wait; do not stop it |

8090 is the default port, rather than 8000, which many other services use; change `PORT` in `.env` if 8090 is taken too. Memory use is not measured on every machine; the application is one small Python process plus one more while a download runs, and
nothing else (no database, no Node).

## 2. First start

- The server makes an **admin token** on its first start. **To read it**, on the computer that runs ModelDepot (the container is named `modeldepot`; `sudo` in front if Docker says `permission denied`):
  ```bash
  docker exec modeldepot cat /data/config/admin-token
  ```
  `/data` is the data folder as the container sees it. On the computer itself the same file is `config/admin-token` inside the data folder: `DATA_DIR` in `.env`, or the folder `data` next to `docker-compose.yml`
  if you set nothing (on Linux it belongs to root, so read it with `sudo`). The token is not written to the container log (the log only names the file). The GUI asks for the token the first time you
  change something (download, delete, settings) and remembers it in that browser. Browsing the library needs no token. To choose your own, set `MIRROR_ADMIN_TOKEN` in `.env`; then there is no file.
- Put your **Hugging Face token** in Settings if you want gated models (Llama, Gemma...). It is stored in `DATA_DIR/config/settings.json` (mode 600) and never shown again.
- If the data folder is **not mounted** (a USB disk missing, a typo in `DATA_DIR`) the server refuses to create it on the system disk and says why in `docker logs`.
  An unexpectedly empty library right after an update is the other sign: check `store_id` in the GUI's Storage page against what you wrote down.

## 3. Using it from other machines

The GUI's **Connect** page shows the exact lines for your server. In short, on each machine that should download from the depot computer:

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
hf download Qwen/Qwen3-0.6B            # or transformers, vLLM, mlx_lm, datasets.load_dataset ...
```

If you set `MIRROR_AUTH_TOKEN`, clients also need `HF_TOKEN=<that token>`. See `CLIENT_SETUP.md` for engine-specific notes.
A model that is not in the library gives a 404 and shows up in the GUI's **Wanted** strip with a Download button.

## 4. Download behaviour

- Downloads run **one at a time** (Settings: up to 4). Add a **download window** (for example `01:00-07:00`) to keep a big download off your daytime internet.
- Pause keeps the partial files; Resume (or a restart of the container) continues where it stopped. Remove discards the partial download.
- A download is refused up front when the volume cannot hold it.
- **A single file over 50 GB works.** The Hugging Face client itself refuses to start one without Xet ("The file is too large to be downloaded using the regular download method ... Install `hf_xet`"); this application does not use Xet, so it lifts that limit and downloads by plain HTTP with resume. Do not install `hf_xet` in the image to get around the message: it is removed on purpose. If a repo failed with that message before 2026-11-05, update the image (section 5) and press Retry: the files that had arrived are kept.
- A Civitai version is stored with what Civitai publishes about it: `README.md` (the model card), `<name>.civitai.info` (Civitai's metadata as JSON; the daily download counters are left out, so the same version always stores the same files) and `<name>.preview.jpeg` (the first image of the version, 450 px wide). Each is optional: if Civitai does not answer for one of them, the model is still stored. Downloading a version again that was stored by an older ModelDepot adds them as a new revision and keeps the old one.
- Every file is checked against Hugging Face's sha256 where one is published, then stored by its own sha256 (identical files are stored once).

## 5. Updating, backing up, TLS

- **Update:** pull the new code, `docker compose up -d --build` (way B: build the new image, copy it over, `docker load` it, `docker compose up -d`). The data folder is untouched.
- **Which version is running:** the footer of every GUI page says `Version x.y.z` (bottom right); the same number is in `GET /api/hub/status` and `/openapi.json` (`info.version`). After an update it must be the new one: an old number means the old image is still running.
- **Back up / copy:** the data folder is plain files: `rsync -a --partial --inplace <data folder>/ <other-computer>:<data folder>/` (`scripts/rsync-to-target.sh` wraps this). Stop the container or avoid copying while a download is being stored.
- **Integrity:** Storage -> "Check integrity" re-hashes every file and lists any that are damaged.
- **TLS** (only if a tool insists on https): put a reverse proxy in front (Caddy, nginx, Traefik, or your NAS's own) that forwards `https://<depot-host>:443` to `http://localhost:8090`.
- Do **not** publish port 8090 to the internet: the Hugging Face routes are open on your LAN by default.

## Troubleshooting

- **`Permission denied` writing to the data folder:** the folder belongs to another user than the container's (root). In `docker-compose.yml` set `user: "<uid>:<gid>"` (the numbers of the folder's owner: `id <user>`).
- **A Civitai download fails with `HTTP 403` right at the start** (versions before 0.2.4): Civitai's firewall refused the server's request because it did not name itself. Update the image (section 5) and retry.
- **A Civitai download fails with `HTTP 401`:** the message carries Civitai's own words. "requires you to be logged in" = the API key (Settings) is missing or was not accepted. "The creator ... has disabled downloads on this file" = the creator allows that file to be used on Civitai only; no key changes that, and the Download page warns about it before you queue it.
- **Download window never opens:** the container's clock zone is UTC unless `TZ` is set in `.env`.
- **A model downloads but the engine cannot find it:** the engine must use the same `HF_ENDPOINT`; `curl -sI http://<depot-host>:8090/<org>/<name>/resolve/main/config.json` should answer 200.
- **`Operation not permitted` in the logs on an old system:** the Docker there predates the image's glibc. In `docker-compose.yml` uncomment `security_opt: seccomp:unconfined`.
- **The older no-Docker install script** (`run-on-synology.sh`) was removed on 2026-11-04: it ran as root without a login, started no GUI or download worker, and its non-root option aborted. It is in the git history.

## Notes for a Synology NAS (DSM)

- Switch on ssh first: Control Panel > Terminal & SNMP > Enable SSH service. Make a folder for the data in File Station (for example `/volume1/docker/modeldepot`) and set `DATA_DIR` to it in `.env`.
- Docker needs root there: type `sudo docker ...` over ssh. If `docker: command not found`, try `/usr/local/bin/docker`. Older DSM versions have only the standalone `docker-compose` (with a dash, no `docker compose` plugin); the files are the same and an override file is merged the same way.
- Files in a shared folder belong to a NAS user: run the container as that user (`user: "<uid>:<gid>"` in `docker-compose.yml`, numbers from `id <user>`).
- TLS: DSM's reverse proxy (Control Panel > Login Portal > Advanced > Reverse Proxy) from `https://<depot-host>:443` to `http://localhost:8090`.
- Port 8000 is often used by other NAS services, which is why the default is 8090.
- `Operation not permitted` on an old DSM: uncomment `security_opt: seccomp:unconfined` in `docker-compose.yml`.
- Way A on the NAS itself needs `git` and Docker Compose there; if it lacks them, use way B from your own computer with `scripts/build-image.sh linux/amd64` (most Synology models have an Intel/AMD CPU; check with `uname -m` over ssh).
