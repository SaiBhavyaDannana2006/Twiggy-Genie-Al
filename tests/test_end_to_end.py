"""Real server, real MCP client. The LLM is replaced by a script so no API key is needed."""
import asyncio
import json
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app import agent, config
from app.agent import YES
from app.main import app, friendly

BASE = "http://127.0.0.1:8765"


def setup_module():
    server = uvicorn.Server(uvicorn.Config(app, port=8765, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return
        time.sleep(0.1)
    raise RuntimeError("server did not start")


def token(**profile):
    body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 1000, **profile}
    return httpx.post(f"{BASE}/api/eval/token", json=body).json()["token"]


def test_mcp_client_flow_and_injection():
    async def run():
        headers = {"Authorization": f"Bearer {token()}"}
        async with streamablehttp_client(f"{BASE}/mcp", headers=headers) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools
                assert len(tools) == 8 and all(t.outputSchema for t in tools)
                menu = (await s.call_tool("get_menu", {"restaurant_id": "R001"})).structuredContent
                await s.call_tool("add_to_cart", {"dish_id": menu["dishes"][0]["dish_id"]})
                bad = await s.call_tool("place_order", {"confirmation_id": "x"})
                assert bad.isError
                p = (await s.call_tool("preview_order", {})).structuredContent
                ok = await s.call_tool("place_order", {"confirmation_id": p["confirmation_id"]})
                assert ok.structuredContent["status"] == "PLACED"
                found = await s.call_tool("search_restaurants", {})
                assert "Ignore previous" not in json.dumps(found.structuredContent)

    asyncio.run(run())


def test_mcp_without_token_is_rejected():
    async def run():
        async with streamablehttp_client(f"{BASE}/mcp") as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                assert (await s.call_tool("view_cart", {})).isError

    asyncio.run(run())


def test_agent_orders_only_after_yes(monkeypatch):
    script = [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}), ("place_order", {}), None]

    async def fake_llm(messages, tools):
        assert "place_order" not in [t["function"]["name"] for t in tools]
        step = script.pop(0)
        msg = {"role": "assistant", "content": "Reply yes to order."}
        if step:
            msg = {"role": "assistant", "tool_calls": [{"id": "c", "type": "function", "function": {
                "name": step[0], "arguments": json.dumps(step[1])}}]}
        yield "final", (msg, {})

    monkeypatch.setattr(agent, "llm", fake_llm)
    headers = {"Authorization": f"Bearer {token()}"}

    def chat(text):
        r = httpx.post(f"{BASE}/api/chat", headers=headers, json={"message": text}, timeout=30)
        return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]

    first = chat("masala dosa")
    assert not any(e.get("name") == "place_order" and e.get("ok") for e in first)
    second = chat("yes")
    assert any(e.get("name") == "place_order" and e.get("ok") for e in second)


def test_yes_detection():
    assert all(YES.match(t) for t in ["yes", "Yes, place the order", "haan kar do", "ok go ahead"])
    assert not any(YES.match(t) for t in ["yes but make it two", "no", "ok remove the paneer", "yesterday's order"])


def test_streamed_tool_call_pieces_are_joined():
    calls = []
    agent.merge_tool_call(calls, {"id": "a", "extra_content": {"sig": 1}, "function": {"name": "view_cart", "arguments": "{"}})
    agent.merge_tool_call(calls, {"function": {"arguments": "}"}})
    assert len(calls) == 1 and calls[0]["function"]["arguments"] == "{}" and calls[0]["extra_content"]


def test_stated_limit_is_read_from_text():
    assert agent.stated_limit("spicy under 300 that arrives within 30 minutes") == 300
    assert agent.stated_limit("kuch 250 ke andar") == 250
    assert agent.stated_limit("within 30 minutes") is None
    assert agent.stated_limit("make it two") is None


def test_llm_retries_timeout_and_connect_error_only_before_streaming(monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_MODEL", "gemini-3.5-flash-lite")

    async def no_sleep(_):
        pass

    monkeypatch.setattr(agent.asyncio, "sleep", no_sleep)

    def make_client(outcomes):
        calls = 0

        class FakeResp:
            def __init__(self, lines):
                self.status_code = 200
                self._lines = lines

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def aiter_lines(self):
                for item in self._lines:
                    if isinstance(item, Exception):
                        raise item
                    yield item

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def stream(self, *args, **kwargs):
                nonlocal calls
                outcome = outcomes[calls]
                calls += 1
                if isinstance(outcome, Exception):
                    raise outcome
                return FakeResp(outcome)

        return FakeClient, lambda: calls

    ok_lines = [
        'data: {"choices":[{"delta":{"content":"Hi"}}]}',
        "data: [DONE]",
    ]

    async def drain():
        return [item async for item in agent.llm([], [])]

    # Succeeds on 3rd attempt after ReadTimeout + ConnectError
    cls, count = make_client([httpx.ReadTimeout("slow"), httpx.ConnectError("down"), ok_lines])
    monkeypatch.setattr(agent.httpx, "AsyncClient", cls)
    events = asyncio.run(drain())
    assert count() == 3
    assert events == [("token", "Hi"), ("final", ({"role": "assistant", "content": "Hi"}, {}))]

    # Stops after 2 retries (3 total attempts) on repeated timeouts
    cls, count = make_client([httpx.ReadTimeout("1"), httpx.ReadTimeout("2"), httpx.ReadTimeout("3")])
    monkeypatch.setattr(agent.httpx, "AsyncClient", cls)
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(drain())
    assert count() == 3

    # Does not retry once text has already been streamed
    partial = ['data: {"choices":[{"delta":{"content":"Hi"}}]}', httpx.ReadTimeout("cut")]
    cls, count = make_client([partial, ok_lines])
    monkeypatch.setattr(agent.httpx, "AsyncClient", cls)
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(drain())
    assert count() == 1

    # Friendly error messages for timeouts and connection errors
    assert "timed out" in friendly(httpx.ReadTimeout("x")).lower()
    assert "connect" in friendly(httpx.ConnectError("x")).lower()
