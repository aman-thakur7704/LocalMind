"""Example external Python client communicating with LocalMind.

External clients only need the LocalMind base URL and an issued API key.
They do NOT need Ollama, model weights, or LlamaIndex installed.

Usage:
    set LOCALMIND_BASE_URL=https://your-gateway-address
    set LOCALMIND_API_KEY=lm_sk_...
    python scripts/client_example.py
"""

import os

import requests


def main() -> int:
    base_url = os.environ.get("LOCALMIND_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    api_key = os.environ.get("LOCALMIND_API_KEY", "").strip()
    model = os.environ.get("LOCALMIND_MODEL", "local-model").strip()

    if not api_key:
        print("Set LOCALMIND_API_KEY environment variable before running this script.")
        return 1

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    print(f"1. Checking /health at {base_url}...")
    health = requests.get(f"{base_url}/health", timeout=10)
    print(f"   HTTP {health.status_code}: {health.json()}")

    print(f"\n2. Listing authorized models at {base_url}/v1/models...")
    models = requests.get(f"{base_url}/v1/models", headers=headers, timeout=10)
    print(f"   HTTP {models.status_code}: {models.json()}")

    print(f"\n3. Sending chat completion for model='{model}'...")
    response = requests.post(
        f"{base_url}/v1/chat/completions",
        headers=headers,
        json={
            "model": model,
            "messages": [
                {"role": "user", "content": "Hello, explain how APIs work in two sentences."}
            ],
        },
        timeout=120,
    )
    print(f"   HTTP {response.status_code}")
    print(response.json())
    return 0 if response.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
