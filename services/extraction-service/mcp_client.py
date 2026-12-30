import json
from typing import Any

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from shared.config.settings import Settings
from shared.schemas import MCPToolRequest, MCPToolResponse
from shared.utilities import TransientError


class MCPClientRouter:
    """
    Client that invokes the standalone MCP microservice over Streamable HTTP (/mcp)
    using the official mcp 2.x SDK, with REST /execute fallback only if needed.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.mcp_endpoint = f"{settings.mcp_service_url.rstrip('/')}/mcp"
        self.rest_endpoint = f"{settings.mcp_service_url.rstrip('/')}/execute"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.mcp_internal_token:
            headers["X-MCP-Token"] = self.settings.mcp_internal_token
        return headers

    async def call_tool_mcp(self, req: MCPToolRequest) -> MCPToolResponse:
        """Invoke standalone MCP server using official MCP Streamable HTTP protocol."""
        tool_args = {
            "document_id": req.document_id,
            "idempotency_key": req.idempotency_key,
            "payload": req.arguments,
        }
        try:
            async with httpx2.AsyncClient(
                headers=self._headers(),
                timeout=self.settings.request_timeout_seconds,
            ) as http_client:
                async with streamable_http_client(
                    self.mcp_endpoint,
                    http_client=http_client,
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        result = await session.call_tool(req.tool_name, arguments=tool_args)
                        text_payload = ""
                        if result.content:
                            first = result.content[0]
                            text_payload = getattr(first, "text", str(first))
                        parsed: dict[str, Any] = json.loads(text_payload) if text_payload else {}
                        return MCPToolResponse.model_validate(parsed)
        except Exception as exc:
            if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, ConnectionError)):
                raise TransientError(f"MCP service unreachable: {exc}") from exc
            return await self.call_tool_rest(req)

    async def call_tool_rest(self, req: MCPToolRequest) -> MCPToolResponse:
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                resp = await client.post(
                    self.rest_endpoint,
                    json=req.model_dump(mode="json"),
                    headers=self._headers(),
                )
            if resp.status_code in (429, 502, 503, 504):
                raise TransientError(f"MCP transient HTTP {resp.status_code}: {resp.text[:200]}")
            resp.raise_for_status()
            return MCPToolResponse.model_validate(resp.json())
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise TransientError(f"MCP REST endpoint unreachable: {exc}") from exc

    async def route(self, req: MCPToolRequest) -> MCPToolResponse:
        return await self.call_tool_mcp(req)
