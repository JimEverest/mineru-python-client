---
name: mineru-python-client
description: Comprehensive Python wrapper for MinerU Precision and Agent APIs with signed uploads, async polling, tests, and CLI example.
version: 1.1.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [mineru, pdf, html, image, python, api, async, polling]
---

# MinerU Python Client

Use this skill when you need a ready-to-use Python implementation for MinerU's document parsing APIs.

What this skill provides:
- Precision API wrapper with token auth
- Agent Lightweight API wrapper without token
- Local file upload via MinerU signed URLs
- Remote URL submission
- Async polling until completion
- HTML routing to `MinerU-HTML` in precision mode
- Unit tests using a fake HTTP session
- Simple CLI runner
- Production bundle helper that downloads the result zip, extracts it safely, and returns common artifact paths
- Directory batch scan/upload/download helper for recursively processing local folders of supported MinerU files
- Callback checksum generation and verification helpers

## Included files

- `templates/mineru_client.py` — main client implementation
- `templates/run_mineru_demo.py` — simple CLI/demo entrypoint
- `templates/test_mineru_client.py` — unit tests
- `references/README.md` — usage notes and examples

## Recommended workflow

1. Copy the template files into your project.
2. Set `MINERU_TOKEN` for precision API usage.
3. Use `precision_parse_local_files()` for local PDF/image/HTML/Office files.
4. Use `precision_parse_url()` when the file already has a stable remote URL.
5. Use `precision_parse_local_directory_bundles()` when you want to scan a folder, batch files by supported model type, and download/unzip all results.
6. Use `agent_parse_local_file()` or `agent_parse_url()` only for lightweight non-HTML tasks.
7. Run the tests with:
   `python3 -m unittest discover -s tests -v`

## Important behavior

- MinerU tasks are asynchronous. The wrapper always submits/uploads first, then polls until `done` or `failed` unless `wait=False` is used.
- Agent API does not support HTML.
- Precision local upload uses `/api/v4/file-urls/batch` even for a single file.
- Signed upload URLs and output URLs are required to be HTTPS.
- Duplicate local basenames are given unique `data_id` values automatically.
- Bundle extraction is guarded against zip-slip paths and refreshes the extraction directory before unpacking.

## Integration tip

For a quick local PDF test:

```bash
MINERU_TOKEN=... python3 run_mineru_demo.py \
  --mode precision-local \
  --input '/path/to/document.pdf' \
  --poll-interval 5 \
  --timeout 600 \
  --extra-format html
```
