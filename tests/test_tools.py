"""Tests for tool registry permissions, execution safety, and AST sandbox."""

from fastapi.testclient import TestClient

from tests.conftest import issue_key


def test_list_tools_and_execute_authorized_tool(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(
        client,
        admin_headers,
        registered_client["id"],
        allowed_tools=["calculate_math", "get_current_time"],
    )
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    listing = client.get("/v1/tools", headers=headers)
    assert listing.status_code == 200
    names = [item["name"] for item in listing.json()["data"]]
    assert names == ["calculate_math", "get_current_time"]

    calc = client.post(
        "/v1/tools/calculate_math",
        headers=headers,
        json={"arguments": {"expression": "sqrt(144) + 5 * 3"}},
    )
    assert calc.status_code == 200, calc.text
    assert calc.json()["result"]["result"] == 27

    now_resp = client.post(
        "/v1/tools/get_current_time",
        headers=headers,
        json={"arguments": {"utc_offset": "+05:30"}},
    )
    assert now_resp.status_code == 200, now_resp.text
    assert now_resp.json()["result"]["utc_offset"] == "+05:30"


def test_unauthorized_tool_and_code_execution_blocked(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(
        client,
        admin_headers,
        registered_client["id"],
        allowed_tools=["calculate_math"],
    )
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    # Registered tool NOT granted to this key
    denied = client.post(
        "/v1/tools/text_stats",
        headers=headers,
        json={"arguments": {"text": "hello world"}},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "tool_not_allowed"

    # Attempt arbitrary code injection inside calculate_math
    inject = client.post(
        "/v1/tools/calculate_math",
        headers=headers,
        json={"arguments": {"expression": "__import__('os').system('echo hacked')"}},
    )
    assert inject.status_code == 400

    # Attempt DoS exponentiation
    dos = client.post(
        "/v1/tools/calculate_math",
        headers=headers,
        json={"arguments": {"expression": "9 ** 9 ** 9"}},
    )
    assert dos.status_code == 400

    # Extra unexpected argument rejected
    extra = client.post(
        "/v1/tools/calculate_math",
        headers=headers,
        json={"arguments": {"expression": "2 + 2", "shell": True}},
    )
    assert extra.status_code == 400

    # Chat request mentioning unauthorized tool is rejected
    chat_denied = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "local-model",
            "messages": [{"role": "user", "content": "Count words."}],
            "allowed_tools": ["text_stats"],
        },
    )
    assert chat_denied.status_code == 403


def test_text_stats_and_authorized_chat_tool_integration(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
    fake_ollama,
) -> None:
    issued = issue_key(
        client,
        admin_headers,
        registered_client["id"],
        allowed_tools=["text_stats", "calculate_math"],
    )
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    stats = client.post(
        "/v1/tools/text_stats",
        headers=headers,
        json={"arguments": {"text": "hello world\nsecond line"}},
    )
    assert stats.status_code == 200
    assert stats.json()["result"]["words"] == 4
    assert stats.json()["result"]["lines"] == 2

    chat_resp = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "local-model",
            "messages": [{"role": "user", "content": "What is 2+2?"}],
            "allowed_tools": ["calculate_math"],
        },
    )
    assert chat_resp.status_code == 200
    chat_calls = [r for r in fake_ollama.captured_requests if r["path"] == "/api/chat"]
    assert len(chat_calls) == 1
    system_msg = chat_calls[0]["body"]["messages"][0]
    assert system_msg["role"] == "system"
    assert "calculate_math" in system_msg["content"]
    assert "text_stats" not in system_msg["content"]
