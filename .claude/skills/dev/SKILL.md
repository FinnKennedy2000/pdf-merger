---
name: dev
description: Start the FastAPI backend and serve the frontend locally
disable-model-invocation: true
---

# Run pdf-merger locally

Start both servers in the background, then report the URLs.

## Backend (port 8000)

```bash
cd backend && ../.venv/bin/uvicorn main:app --reload --port 8000
```

## Frontend (port 8080)

```bash
cd frontend && python3 -m http.server 8080
```

Open http://localhost:8080 — `frontend/app.js` already switches `API_BASE` to
`http://localhost:8000` on localhost/127.0.0.1, so no config edit is needed.
Opening the frontend from a `file://` path instead of the HTTP server breaks
that check and sends requests to the `/api` Vercel rewrite.

## Checks

- `curl -s localhost:8000/health` → `{"status":"ok"}`
- Sessions land in `/tmp/sessions` (`TEMP_DIR` in `backend/config.py`), swept
  hourly by the `cleanup_loop` in `main.py`.
- `.doc` and `.rtf` uploads shell out to LibreOffice (`soffice`). It is in the
  Docker image but may not be installed locally — those conversions fail with a
  missing-binary error if `command -v soffice` comes back empty.
