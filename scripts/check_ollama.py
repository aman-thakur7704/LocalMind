"""Check local Ollama daemon availability and downloaded models.

Usage:
    python scripts/check_ollama.py
"""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.exceptions import LocalMindError  # noqa: E402
from app.llm.ollama_client import OllamaClient  # noqa: E402


def main() -> int:
    settings = get_settings()
    client = OllamaClient(settings)

    print(f"Configured Ollama URL : {settings.ollama_base_url}")
    print(f"Loopback-only check   : {'OK' if settings.is_ollama_local else 'WARNING (non-local host!)'}")
    print(f"Default model alias   : {settings.default_model_alias}")
    print(f"Default Ollama model  : {settings.default_ollama_model}")
    print()

    reachable, version = client.check_health()
    if not reachable:
        print("Ollama status         : UNREACHABLE")
        print("Start Ollama locally and ensure it listens on 127.0.0.1:11434.")
        return 1

    print(f"Ollama status         : REACHABLE (version={version or 'unknown'})")
    try:
        models = client.list_models()
    except LocalMindError as exc:
        print(f"Failed to list models : {exc.message}")
        return 1

    if not models:
        print("Installed models      : NONE")
        print(f"Pull one manually     : ollama pull {settings.default_ollama_model}")
        return 2

    print("Installed models:")
    for item in models:
        name = item.get("name", "<unknown>")
        size_bytes = item.get("size", 0)
        size_gb = size_bytes / (1024**3) if isinstance(size_bytes, (int, float)) else 0.0
        print(f"  - {name} ({size_gb:.2f} GB)")

    if client.has_model(settings.default_ollama_model):
        print(f"\nReady: '{settings.default_ollama_model}' is available locally.")
        return 0

    print(
        f"\nNotice: '{settings.default_ollama_model}' is not pulled yet.\n"
        f"Either run 'ollama pull {settings.default_ollama_model}' or update "
        "LOCALMIND_DEFAULT_OLLAMA_MODEL in .env."
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
