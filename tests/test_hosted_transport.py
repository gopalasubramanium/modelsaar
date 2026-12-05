import asyncio

import httpx
import pytest
from hosted_fixtures import ToolApi
from starlette.responses import PlainTextResponse

from modelsaar.config import Config
from modelsaar.hosted_tools import HostedTools, ToolFailure, _bounded_bytes


def test_tool_connections_do_not_retain_cookies():
    api = ToolApi()
    api.start()
    api.weather_body = PlainTextResponse("sunny", headers={"Set-Cookie": "forecast=sunny; Path=/"})

    async def run():
        tools = HostedTools(Config(), None, None)
        try:
            client = tools._http_client()
            for _ in range(2):
                reply = await client.get(f"http://{api.host}/v1/weather/orchard")
                assert reply.text == "sunny"
            assert all("cookie" not in record["headers"] for record in api.requests)
        finally:
            await tools.aclose()

    try:
        asyncio.run(run())
    finally:
        api.stop()


def test_transport_budget_counts_utf8_bytes_before_line_decoding():
    async def run():
        async def chunks():
            yield "界".encode()
            yield "面".encode()

        response = httpx.Response(200, content=chunks())
        bounded = _bounded_bytes(response, 5)
        assert await anext(bounded) == "界".encode()
        with pytest.raises(ToolFailure) as exc:
            await anext(bounded)
        assert exc.value.code == "response_too_large"

    asyncio.run(run())
