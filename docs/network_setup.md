# Network Configuration & External Connectivity Guide

LocalMind is designed so that **Ollama stays strictly private** on your laptop while only the **authenticated FastAPI gateway** is reachable by external clients.

> **Security rule:** Never expose port `11434` (Ollama) to your LAN, router port forwarding, ngrok, or Cloudflare Tunnel.

```text
[External Client]
       │  HTTPS + Bearer lm_sk_...
       ▼
[Cloudflare Tunnel / ngrok]
       │  http://127.0.0.1:8000
       ▼
[LocalMind FastAPI Gateway]   (Auth, Permissions, Guardrails, Rate Limits, Tools)
       │  http://127.0.0.1:11434 (loopback only)
       ▼
[Ollama Local Runtime]        (Open-weight model inference on laptop)
```

---

## 1. Pre-Exposure Security Checklist

Before opening a tunnel or forwarding any port:

1. **Keep Ollama on loopback only**
   - Verify `OLLAMA_HOST` is unset or set to `127.0.0.1:11434` (not `0.0.0.0`).
   - Run `python scripts/check_ollama.py` and confirm `Loopback-only check : OK`.
2. **Enable strong administrator credentials**
   - Run `python scripts/bootstrap_admin.py` and set `LOCALMIND_ADMIN_API_KEY_HASH` and `LOCALMIND_API_KEY_PEPPER` in `.env`.
   - Disable interactive OpenAPI docs before public exposure if desired: `LOCALMIND_DOCS_ENABLED=false`.
3. **Keep FastAPI bound to localhost when using a tunnel**
   - Run Uvicorn on `127.0.0.1:8000` (do not bind `0.0.0.0` unless you intentionally configure LAN firewall rules).
4. **Verify firewall rules**
   - In Windows Defender Firewall, ensure inbound TCP port `11434` is **blocked** on Public and Private networks.
5. **Issue minimal-privilege client keys**
   - Restrict each client key's `allowed_models`, `allowed_endpoints`, `allowed_tools`, `expires_in_days`, `rate_limit_per_minute`, and `max_requests_per_day`.

---

## 2. Option A — Cloudflare Tunnel (Recommended for Initial MVP)

Cloudflare Tunnel provides outbound-only HTTPS without modifying router settings or revealing your home IP address.

### Install `cloudflared` (Windows)

```powershell
winget install --id Cloudflare.cloudflared
```

### Start a temporary Quick Tunnel (testing only)

1. Start LocalMind in terminal 1:
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
2. Start the tunnel in terminal 2:
   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8000
   ```
   (Or run `.\scripts\start_tunnel.ps1 -Provider cloudflared -Port 8000`.)
3. Copy the generated `https://<random>.trycloudflare.com` URL and share **only** that URL plus the scoped `lm_sk_...` client key (never your admin key).

For a persistent hostname (`https://llm.yourdomain.com`), use a named tunnel (`cloudflared tunnel login`, `cloudflared tunnel create localmind`, DNS route, and ingress rule pointing exclusively to `http://127.0.0.1:8000`).

---

## 3. Option B — ngrok

### Install and authenticate ngrok

1. Install ngrok (e.g. `winget install ngrok.ngrok` or from ngrok's official site).
2. Configure your auth token:
   ```powershell
   ngrok config add-authtoken <YOUR_NGROK_TOKEN>
   ```
3. Expose **only** port `8000`:
   ```powershell
   ngrok http http://127.0.0.1:8000
   ```
   (Or run `.\scripts\start_tunnel.ps1 -Provider ngrok -Port 8000`.)
4. Share the displayed `https://<id>.ngrok-free.app` forwarding URL and the client's API key.

> Note: Keep ngrok's local inspector (`127.0.0.1:4040`) private; do not share raw request captures that contain Authorization headers.

---

## 4. Option C — Router Port Forwarding (Advanced / Not Recommended for Initial Testing)

Router port forwarding exposes your public IP address directly and requires manual TLS termination. Only use this if you fully manage HTTPS and network security:

1. Place a TLS-terminating reverse proxy (e.g., Caddy or Nginx with valid certificates) in front of `127.0.0.1:8000`.
2. Forward **only** TCP `443` from the router to the reverse proxy host.
3. Never forward TCP `8000` unencrypted or TCP `11434` (Ollama).
4. Restrict source IPs via firewall rules when clients have static addresses.

---

## 5. Testing From Another Machine

Replace `https://your-gateway-address` and `lm_sk_your_client_key`:

### cURL

```bash
# 1. Gateway health check (no key required)
curl https://your-gateway-address/health

# 2. List permitted models
curl https://your-gateway-address/v1/models \
  -H "Authorization: Bearer lm_sk_your_client_key"

# 3. Chat completion request
curl https://your-gateway-address/v1/chat/completions \
  -H "Authorization: Bearer lm_sk_your_client_key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "local-model",
    "messages": [{"role": "user", "content": "Explain how APIs work."}]
  }'
```

### Python (`requests`)

```bash
set LOCALMIND_BASE_URL=https://your-gateway-address
set LOCALMIND_API_KEY=lm_sk_your_client_key
python scripts/client_example.py
```

When finished testing, press `Ctrl+C` in the tunnel terminal to close external access immediately.
