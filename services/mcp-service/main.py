from contextlib import asynccontextmanager
from typing import Any

from executor import SERVICE_NAME, MCPToolExecutor
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.schemas import MCPAuditRecord, MCPToolDescriptor, MCPToolRequest, MCPToolResponse

settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)
executor = MCPToolExecutor(settings)

# Official MCP Server exposing all 11 tools over Streamable HTTP (mcp 2.x)
mcp_server = MCPServer("DocAgent-MCP-Router")


async def _dispatch(tool_name: str, document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    resp = await executor.execute(
        MCPToolRequest(
            document_id=document_id,
            tool_name=tool_name,
            arguments=payload,
            idempotency_key=idempotency_key,
            caller_service="mcp-client",
        )
    )
    return resp.model_dump_json()


@mcp_server.tool(description="Create a new employee record in the HR Onboarding data product.")
async def create_employee(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("create_employee", document_id, idempotency_key, payload)


@mcp_server.tool(description="Update an existing employee record in the HR Onboarding data product.")
async def update_employee(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("update_employee", document_id, idempotency_key, payload)


@mcp_server.tool(description="Get an employee record by employee_id from the HR data product.")
async def get_employee(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("get_employee", document_id, idempotency_key, payload)


@mcp_server.tool(description="Register a new vendor in the Procurement data product.")
async def create_vendor(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("create_vendor", document_id, idempotency_key, payload)


@mcp_server.tool(description="Update an existing vendor in the Procurement data product.")
async def update_vendor(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("update_vendor", document_id, idempotency_key, payload)


@mcp_server.tool(description="Create a purchase order in the Procurement data product.")
async def create_purchase_order(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("create_purchase_order", document_id, idempotency_key, payload)


@mcp_server.tool(description="Get a vendor record by vendor_id from the Procurement data product.")
async def get_vendor(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("get_vendor", document_id, idempotency_key, payload)


@mcp_server.tool(description="Create an invoice in the Finance & Accounts Payable data product.")
async def create_invoice(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("create_invoice", document_id, idempotency_key, payload)


@mcp_server.tool(description="Update an existing invoice in the Finance data product.")
async def update_invoice(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("update_invoice", document_id, idempotency_key, payload)


@mcp_server.tool(description="Record a receipt or expense in the Finance data product.")
async def record_expense(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("record_expense", document_id, idempotency_key, payload)


@mcp_server.tool(description="Get an invoice record by invoice_id from the Finance data product.")
async def get_invoice(document_id: str, idempotency_key: str, payload: dict[str, Any]) -> str:
    return await _dispatch("get_invoice", document_id, idempotency_key, payload)


mcp_app = mcp_server.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp_server.session_manager.run():
        log_event(
            logger,
            SERVICE_NAME,
            "Standalone MCP service started",
            extra={"tool_count": len(executor.registry), "mcp_path": "/mcp"},
        )
        yield


app = FastAPI(title="DocAgent Standalone MCP Service", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _verify_token(token: str | None) -> None:
    if settings.mcp_internal_token and token != settings.mcp_internal_token:
        raise HTTPException(status_code=401, detail="Invalid or missing X-MCP-Token header.")


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "protocol": "mcp-streamable-http",
        "mcp_endpoint": "/mcp",
        "tools_registered": len(executor.registry),
        "audit_count": len(executor._audit_log),
    }


@app.get("/tools", response_model=list[MCPToolDescriptor])
def list_tools() -> list[MCPToolDescriptor]:
    return executor.list_descriptors()


@app.get("/audit", response_model=list[MCPAuditRecord])
def list_audit(limit: int = Query(default=100, ge=1, le=500)) -> list[MCPAuditRecord]:
    return executor.list_audit(limit=limit)


@app.post("/execute", response_model=MCPToolResponse)
async def execute_tool(
    req: MCPToolRequest,
    x_mcp_token: str | None = Header(default=None, alias="X-MCP-Token"),
) -> MCPToolResponse:
    _verify_token(x_mcp_token)
    return await executor.execute(req)


# Mount official MCP Streamable HTTP endpoint at /mcp
app.mount("/", mcp_app)
