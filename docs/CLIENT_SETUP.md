# Client Setup

How to point each inference engine at the mirror. Every engine that builds on
`huggingface_hub` needs only **two environment variables**; the rest are
URL-based or local-file paths.

Set these once (in `~/.bashrc`, `~/.zshrc`, or per-shell):

```bash
export HF_ENDPOINT=http://<depot-host>:8090       # the address of the computer ModelDepot runs on
export HF_HUB_DISABLE_XET=1                         # avoid the Xet chunk protocol
```

> Replace `<depot-host>` with the address of the computer ModelDepot runs on (its
> name or IP address), and 8090 with your port if you changed it (or 443 if a
> reverse proxy with TLS is in front — in which case use `https://`).

---

## Engines that honor HF_ENDPOINT (the easy ones)

These all call `huggingface_hub` under the hood, so the two env vars above are
the entire configuration. No per-engine patching.

### transformers / diffusers

```python
from transformers import AutoModelForCausalLM, AutoTokenizer
# These resolve through HF_ENDPOINT automatically.
tok = AutoTokenizer.from_pretrained("mistralai/Mistral-7B-Instruct-v0.2")
model = AutoModelForCausalLM.from_pretrained("mistralai/Mistral-7B-Instruct-v0.2")
```

```python
from diffusers import StableDiffusionPipeline
pipe = StableDiffusionPipeline.from_pretrained("runwayml/stable-diffusion-v1-5")
```

### vLLM

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
vllm serve mistralai/Mistral-7B-Instruct-v0.2 --port 8001
```

`--model` accepts a repo id; vLLM resolves it through `huggingface_hub`, which
honors `HF_ENDPOINT`.

### TGI (Text Generation Inference)

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
docker run --gpus all -p 8080:80 \
  -e HF_ENDPOINT=$HF_ENDPOINT -e HF_HUB_DISABLE_XET=1 \
  ghcr.io/huggingface/text-generation-inference:latest \
  --model-id mistralai/Mistral-7B-Instruct-v0.2
```

### MLX (Apple Silicon)

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
python -m mlx_lm.generate --model mlx-community/Llama-3.2-1B-Instruct-4bit \
  --prompt "hello"
```

`mlx_lm` uses `huggingface_hub`, so it honors `HF_ENDPOINT`.

### huggingface_hub CLI

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
hf download mistralai/Mistral-7B-Instruct-v0.2 \
  --local-dir ./mistral
```

`--local-dir` puts plain files in a folder you choose, which is what an app that asks you for a model file needs. Without it the files go into Hugging Face's cache folder
(`~/.cache/huggingface`), which is meant for programs. Without a terminal: the repository page in the GUI has a Download button on every file and *Download all as .zip*.

---

## Ollama

Ollama pulls GGUFs from Hugging Face via the `hf.co/<user>/<repo>:<file>` form,
and **honors `HF_ENDPOINT`** for that resolution:

```bash
export HF_ENDPOINT=http://<depot-host>:8090
export HF_HUB_DISABLE_XET=1
ollama pull hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M
ollama run hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M
```

The `:<quantization>` selects the GGUF file within the repo. For airgapped use
(no HF endpoint at all), you can also load a local file:

```bash
# Download the GGUF from the mirror directly, then create from the local path:
curl -O http://<depot-host>:8090/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_K_M.gguf
ollama create myllama -f - <<EOF
FROM ./Llama-3.2-1B-Instruct-Q4_K_M.gguf
EOF
```

---

## llama.cpp

`llama-server` loads a model from a local path or a direct URL. Point it at the
mirror's `/resolve/` endpoint:

```bash
# Download the GGUF from the mirror at startup:
./llama-server --model-url http://<depot-host>:8090/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_K_M.gguf

# Or load a file you already pulled:
curl -O http://<depot-host>:8090/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_K_M.gguf
./llama-server -m ./Llama-3.2-1B-Instruct-Q4_K_M.gguf
```

llama.cpp does **not** use `huggingface_hub`; it just streams the URL, so
`HF_ENDPOINT` is irrelevant here — use the full `/resolve/` URL.

---

## LM Studio (the documented exception)

LM Studio has its own internal model catalog and does not honor `HF_ENDPOINT`.
The supported path is **local-file import**: pull the GGUF from the mirror, then
import it into LM Studio.

```bash
# Pull the GGUF from the mirror:
curl -O http://<depot-host>:8090/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_K_M.gguf
```

Then in LM Studio: **folder icon → My Models → Import** (point at the downloaded
`.gguf`). See LM Studio's
[import-model docs](https://lmstudio.ai/docs/app/advanced/import-model). We do
not emulate LM Studio's proprietary catalog — that's intentional.

---

## Verifying it works

Quick smoke test from any client machine:

```bash
# 1. Metadata endpoint:
curl -s http://<depot-host>:8090/api/models/mistralai/Mistral-7B-Instruct-v0.2 | jq .sha

# 2. Resolve a small file and check the three HF headers are present:
curl -sI http://<depot-host>:8090/mistralai/Mistral-7B-Instruct-v0.2/resolve/main/config.json \
  | grep -iE 'X-Repo-Commit|ETag|Content-Length'

# 3. Full client flow (transformers):
HF_ENDPOINT=http://<depot-host>:8090 HF_HUB_DISABLE_XET=1 \
  python -c "from transformers import AutoConfig; print(AutoConfig.from_pretrained('mistralai/Mistral-7B-Instruct-v0.2').model_type)"
```

If step 3 prints `mistral`, the mirror is serving correctly and the engine is
consuming it.

---

## Datasets

The same two variables. A dataset is addressed like on the Hub:

```bash
hf download HuggingFaceH4/ultrachat_200k --repo-type dataset
```
```python
from datasets import load_dataset
ds = load_dataset("HuggingFaceH4/ultrachat_200k")       # resolves through HF_ENDPOINT
```

## When the server has a token (`MIRROR_AUTH_TOKEN`)

```bash
export HF_TOKEN=<the token>          # huggingface_hub sends it as "Authorization: Bearer ..."
```

`curl` and llama.cpp's `--model-url` need the header too: `curl -H "Authorization: Bearer <token>" ...`.

## Publishing your own models and datasets

The same client publishes to this server. Publishing needs the **admin token** (`MIRROR_ADMIN_TOKEN`, or the file `<data folder>/config/admin-token`; to show it: `docker exec modeldepot cat /data/config/admin-token`);
the read token (`MIRROR_AUTH_TOKEN`) can only download.

```bash
export HF_ENDPOINT=http://<depot-host>:<port>
export HF_HUB_DISABLE_XET=1                  # required: Xet upload is not implemented
export HF_TOKEN=<the admin token>
```
```python
from huggingface_hub import HfApi
api = HfApi()
api.create_repo("lab/my-model", exist_ok=True)                       # repo_type="dataset" for a dataset; no organisation = the server's namespace
api.upload_folder(folder_path="./my-model", repo_id="lab/my-model")  # large files go through LFS automatically
api.upload_file(path_or_fileobj="notes.md", path_in_repo="notes.md", repo_id="lab/my-model")
# or: hf upload lab/my-model ./my-model        hf upload lab/my-data ./train.jsonl data/train.jsonl --repo-type dataset
```

Each upload is one new revision of `main`; earlier revisions stay downloadable by their commit id. No branches or pull requests, no private repos
(`MIRROR_AUTH_TOKEN` makes the whole mirror private). The namespace a bare name gets is `MIRROR_NAMESPACE` (default `local`). Details: `API_COMPATIBILITY.md`, "Uploading".

## A model is not there

The server answers 404 and remembers the request: open the GUI, the Library shows it under "Wanted" with a Download button.
