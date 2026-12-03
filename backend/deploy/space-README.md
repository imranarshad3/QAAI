---
title: Verity QA API
emoji: 🧪
colorFrom: indigo
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# Verity QA API

The backend for Verity QA: a local-first AI-assisted QA testing platform. It
drives a Playwright browser, stores test evidence and serves the API that the
web UI talks to.

This Space holds no secrets in its files. It reads them from the environment:

| Variable | Purpose |
| --- | --- |
| `VERITY_API_TOKEN` | Shared token every `/api/v1` request must present. Without it the API answers anyone. |
| `VERITY_CORS_ORIGINS` | Comma-separated origins allowed to call the API, e.g. the deployed UI. |
| `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | Optional. Manual QA works without any of them. |

Storage is ephemeral: this Space has no persistent disk, so the database and
captured screenshots are lost whenever it restarts or rebuilds.
