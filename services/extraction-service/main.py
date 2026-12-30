import time
from contextlib import asynccontextmanager

from bedrock_adapter import build_extractor
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from mcp_client import MCPClientRouter

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.schemas import ExtractionRequest, ExtractionResult, MCPToolRequest, MCPToolResponse
from shared.utilities import TransientError

SERVICE_NAME = "extraction-service"

settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)
extractor = build_extractor(settings)
mcp_router = MCPClientRouter(settings)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_event(
        logger,
        SERVICE_NAME,
        "Extraction service started",
        extra={
            "llm_mode": settings.llm_mode,
            "model_id": settings.bedrock_model_id,
            "mcp_url": settings.mcp_service_url,
        },
    )
    yield


app = FastAPI(
    title="DocAgent Extraction & Routing Service",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "llm_mode": settings.llm_mode,
        "model_id": settings.bedrock_model_id,
        "mcp_service_url": settings.mcp_service_url,
    }


@app.post("/extract", response_model=ExtractionResult)
def extract_document(req: ExtractionRequest) -> ExtractionResult:
    started = time.perf_counter()
    try:
        result = extractor.extract(req)
    except TransientError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        log_event(
            logger,
            SERVICE_NAME,
            "Extraction failed",
            document_id=req.document_id,
            error=str(exc),
        )
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    elapsed_ms = (time.perf_counter() - started) * 1000
    log_event(
        logger,
        SERVICE_NAME,
        "Document classified and extracted",
        document_id=req.document_id,
        processing_time_ms=elapsed_ms,
        extraction_method=req.extraction_method,
        model=result.model_used,
        classification=f"{result.domain.value}/{result.document_type}",
        mcp_tool=result.recommended_tool,
        extra={"confidence": result.confidence, "missing_fields": result.missing_fields},
    )
    return result


@app.post("/route", response_model=MCPToolResponse)
async def route_to_mcp(req: MCPToolRequest) -> MCPToolResponse:
    started = time.perf_counter()
    try:
        resp = await mcp_router.route(req)
    except TransientError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    elapsed_ms = (time.perf_counter() - started) * 1000
    log_event(
        logger,
        SERVICE_NAME,
        "Routed document to standalone MCP service",
        document_id=req.document_id,
        processing_time_ms=elapsed_ms,
        mcp_tool=req.tool_name,
        extra={"success": resp.success, "target_product": resp.target_product, "duplicate": resp.duplicate},
    )
    return resp
