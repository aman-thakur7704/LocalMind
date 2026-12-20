# LocalMind — Self-Hosted LLM Access Gateway (Phase 1 MVP)

LocalMind is a self-hosted, security-focused LLM access gateway built with **FastAPI**, **LlamaIndex**, **SQLAlchemy/SQLite**, and **Ollama**. It exposes an open-weight model running locally on your laptop through authenticated, policy-controlled, OpenAI-compatible HTTP endpoints—without ever exposing Ollama directly or calling any commercial LLM API.

External clients only need:
1. Your LocalMind gateway base URL (e.g., via Cloudflare Tunnel or ngrok).
2. A scoped API key issued by your server (`lm_sk_...`).
3. Any HTTP client (`requests`, `cURL`, etc.).

---

## Architecture

```text
External Client (cURL / Python / HTTP SDK)
        │  HTTPS + Authorization: Bearer lm_sk_...
        ▼
LocalMind FastAPI Gateway (127.0.0.1:8000)
  ├─ Request guardrail middleware (size limit, security headers, request ID, metadata audit logs)
  ├─ Authentication & authorization (hashed keys, expiration, revocation, scopes, rate limits, quotas)
  ├─ Tool registry & controlled executor (allowlisted deterministic tools only)
  └─ LLM orchestration layer (LlamaIndex CustomLLM adapter + future RAG hook)
        │  HTTP loopback only (127.0.0.1:11434)
        ▼
Local Ollama Runtime (open-weight model on your laptop)
```

### Design Principles
- **Local-only inference:** Zero OpenAI, Anthropic, Grok, or other commercial model API integrations.
- **No plaintext API keys:** Cryptographically random keys (`256` bits of entropy) stored strictly as SHA-256 (or HMAC-SHA256 with `LOCALMIND_API_KEY_PEPPER`) digests; plaintext keys are displayed **once** upon creation or rotation.
- **Separated admin credentials:** `/admin/*` endpoints fail closed (`503`) until configured via environment variables (`LOCALMIND_ADMIN_API_KEY_HASH` recommended). Client keys can never authenticate as admin.
- **Metadata-only usage logging:** Tracks timestamps, request IDs, client/key IDs, model IDs, tool names, status codes, latency, and token counts—**never** prompts, model responses, or raw API keys.
- **Strict tool sandboxing:** Only explicitly registered, allowlisted Python handlers may execute (`get_current_time`, `calculate_math` via safe AST parsing, `text_stats`). Zero `eval`, `exec`, shell, or arbitrary code execution.
- **Secret redaction:** Logging filters scrub `lm_sk_*`, `lm_admin_*`, `Bearer` tokens, `X-Admin-Key` values, and configured secrets automatically.

---

## Project Structure

```text
LocalMind/
├── app/
│   ├── main.py                  # FastAPI app factory & lifespan startup
│   ├── api/
│   │   ├── dependencies.py      # DB session, admin auth, client auth & limit checks
│   │   └── routes/              # health, models, chat, tools, admin endpoints
│   ├── auth/
│   │   ├── api_keys.py          # Key generation, hashing, auth, revoke, rotate
│   │   └── permissions.py       # Endpoint, model, and tool authorization rules
│   ├── core/
│   │   ├── config.py            # Pydantic Settings (.env loader, no hardcoded secrets)
│   │   ├── exceptions.py        # Domain errors & OpenAI-compatible error handlers
│   │   ├── logging_config.py    # Log formatting + credential redaction filter
│   │   └── security.py          # CSPRNG keys, HMAC/SHA-256, constant-time verify
│   ├── database/
│   │   ├── connection.py        # SQLite engine (FKs, WAL, busy_timeout) & sessions
│   │   └── entities.py          # Client, ApiKey, ModelConfig, ToolConfig, UsageLog
│   ├── llm/
│   │   ├── ollama_client.py     # Hardened HTTP client for local Ollama only
│   │   ├── llamaindex_service.py# LlamaIndex CustomLLM wrapper, FunctionTool & RAG hook
│   │   └── orchestration.py     # Decoupled inference & guardrail orchestration
│   ├── middleware/
│   │   ├── authentication.py    # Body size caps, security headers, audit logging
│   │   └── rate_limiting.py     # Sliding-window thread-safe rate limiter
│   ├── schemas/                 # Pydantic request/response contracts
│   ├── services/                # Client, model alias, and usage services
│   └── tools/
│       ├── builtin_tools.py     # Safe deterministic built-in tools
│       ├── registry.py          # SQLite-backed allowlisted tool registry
│       └── executor.py          # Authorized, schema-validated, timed execution
├── docs/
│   └── network_setup.md         # External connectivity (Cloudflare Tunnel, ngrok, firewall)
├── scripts/
│   ├── bootstrap_admin.py       # Generate admin hash + key pepper
│   ├── check_ollama.py          # Verify local Ollama status & pulled models
│   ├── client_example.py        # Sample remote client using requests
│   └── start_tunnel.ps1         # Safe manual tunnel helper (blocks port 11434)
├── tests/                       # Automated Pytest suite (mocked + optional live Ollama)
├── .env.example
├── .gitignore
├── pytest.ini
└── requirements.txt
```

---

## Quick Start (Local Setup)

### 1. Create and activate the Python environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> Note: `llama-index-llms-ollama` is listed in `requirements.txt` for compatibility with LlamaIndex's Ollama ecosystem. LocalMind routes all Ollama HTTP calls through its hardened `app/llm/ollama_client.py` inside a `llama_index.core.llms.CustomLLM` adapter so timeouts, loopback checks, and error sanitization remain strictly enforced.

### 2. Install and configure Ollama (manual step)

1. Install Ollama from https://ollama.com.
2. Pull an open-weight model suited to your laptop's RAM/VRAM (example):
   ```powershell
   ollama pull llama3.2:3b
   ```
3. Verify Ollama stays local and reachable:
   ```powershell
   python scripts/check_ollama.py
   ```

### 3. Configure `.env`

```powershell
Copy-Item .env.example .env
python scripts/bootstrap_admin.py
```

Copy the generated `LOCALMIND_ADMIN_API_KEY_HASH` and `LOCALMIND_API_KEY_PEPPER` into `.env`, store the printed `ADMIN_KEY` safely, and set `LOCALMIND_DEFAULT_OLLAMA_MODEL` to match the model you pulled in Ollama (e.g., `llama3.2:3b`).

### 4. Start LocalMind

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify health:

```powershell
curl http://127.0.0.1:8000/health
```

Interactive OpenAPI docs (when `LOCALMIND_DOCS_ENABLED=true`): `http://127.0.0.1:8000/docs`.

---

## API Endpoints

| Endpoint | Method | Auth | Description |
|---|---|---|---|
| `/health` | `GET` | Public (rate-limited) | Server status & Ollama reachability |
| `/v1/models` | `GET` | Client API key | List models permitted for the key |
| `/v1/chat/completions` | `POST` | Client API key | OpenAI-compatible chat completion via LlamaIndex + Ollama |
| `/v1/tools` | `GET` | Client API key | List tools permitted for the key |
| `/v1/tools/{name}` | `POST` | Client API key | Execute a registered, authorized tool |
| `/admin/clients` | `POST` | Admin key | Register a new client |
| `/admin/clients` | `GET` | Admin key | List registered clients |
| `/admin/keys` | `POST` | Admin key | Generate a scoped API key (shown **once**) |
| `/admin/keys` | `GET` | Admin key | View API key metadata (never raw keys or hashes) |
| `/admin/keys/{id}` | `DELETE` | Admin key | Revoke an API key immediately |
| `/admin/keys/{id}/rotate` | `POST` | Admin key | Rotate an active/expired key & revoke old key atomically |

All admin endpoints accept either `X-Admin-Key: <ADMIN_KEY>` or `Authorization: Bearer <ADMIN_KEY>`. Client endpoints strictly require `Authorization: Bearer lm_sk_...`.

---

## Admin Workflow & Client Usage Examples

### 1. Register a client (Admin)

```bash
curl -X POST http://127.0.0.1:8000/admin/clients \
  -H "X-Admin-Key: <YOUR_ADMIN_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"name": "mobile-demo-app", "description": "External test client"}'
```

### 2. Generate a scoped API key (Admin)

```bash
curl -X POST http://127.0.0.1:8000/admin/keys \
  -H "X-Admin-Key: <YOUR_ADMIN_KEY>" \
  -H "Content-Type: application/json" \
  -d '{
    "client_id": "<CLIENT_ID_FROM_STEP_1>",
    "name": "demo-key-1",
    "allowed_models": ["local-model"],
    "allowed_endpoints": ["/v1/models", "/v1/chat/completions", "/v1/tools", "/v1/tools/{name}"],
    "allowed_tools": ["get_current_time", "calculate_math"],
    "expires_in_days": 30,
    "rate_limit_per_minute": 20,
    "max_requests_per_day": 200
  }'
```

Save `api_key` from the response immediately—it is hashed before storage and **cannot be retrieved again**.

### 3. Call the gateway from an external client (Python)

```python
import os
import requests

API_URL = "https://your-server-address/v1/chat/completions"
API_KEY = os.environ["LOCALMIND_API_KEY"]

response = requests.post(
    API_URL,
    headers={"Authorization": f"Bearer {API_KEY}"},
    json={
        "model": "local-model",
        "messages": [{"role": "user", "content": "Hello, explain how APIs work."}],
    },
    timeout=120,
)
print(response.json())
```

### 4. Execute an authorized tool (cURL)

```bash
curl -X POST https://your-server-address/v1/tools/calculate_math \
  -H "Authorization: Bearer lm_sk_client_xxxxx" \
  -H "Content-Type: application/json" \
  -d '{"arguments": {"expression": "sqrt(144) + 5 * 3"}}'
```

### 5. Rotate or revoke a key (Admin)

```bash
# Rotate (issues a new key and revokes the old key)
curl -X POST http://127.0.0.1:8000/admin/keys/<KEY_ID>/rotate \
  -H "X-Admin-Key: <YOUR_ADMIN_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"expires_in_days": 30, "revoke_old": true}'

# Revoke immediately
curl -X DELETE http://127.0.0.1:8000/admin/keys/<KEY_ID> \
  -H "X-Admin-Key: <YOUR_ADMIN_KEY>"
```

---

## External Connectivity

Do **not** expose Ollama directly. See [docs/network_setup.md](docs/network_setup.md) for step-by-step instructions to expose only the FastAPI gateway via **Cloudflare Tunnel**, **ngrok**, or secured router port forwarding, plus firewall checks and remote verification commands.

---

## Running Automated Tests

All unit and API tests mock Ollama calls so no live model download is required:

```powershell
.\.venv\Scripts\python.exe -m pytest -m "not ollama" -v
```

To also run the live Ollama integration test (requires Ollama running and `LOCALMIND_DEFAULT_OLLAMA_MODEL` pulled):

```powershell
.\.venv\Scripts\python.exe -m pytest -m ollama -v
```

---

## Phase 1 Limitations & Natural Next Steps

- Non-streaming completions only (`stream: true` and `n > 1` return `400`).
- In-memory sliding-window rate limiting (single-process MVP; move to Redis/persistent store when scaling horizontally).
- RAG extension hook (`LlamaIndexService.retrieve_rag_context`) is stubbed cleanly and returns `None` until a local vector index is attached in Phase 2.
- No frontend dashboard in Phase 1.
