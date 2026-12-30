import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import JSON, DateTime, Float, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.models import make_engine, make_session_factory

SERVICE_NAME = "procurement-data-product"
settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)


class ProcurementBase(DeclarativeBase):
    pass


class VendorRow(ProcurementBase):
    __tablename__ = "vendors"

    vendor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor_name: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(256), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    address: Mapped[str | None] = mapped_column(String(512), nullable=True)
    category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_document_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )


class PurchaseOrderRow(ProcurementBase):
    __tablename__ = "purchase_orders"

    po_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    po_number: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    vendor: Mapped[str] = mapped_column(String(256))
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    po_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    delivery_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(String(128), nullable=True)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="ISSUED")
    source_document_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


engine = make_engine(settings.procurement_database_url, schema="procurement")
ProcurementBase.metadata.create_all(engine)
SessionLocal = make_session_factory(engine)


class VendorCreate(BaseModel):
    vendor_name: str = Field(..., min_length=1)
    email: str | None = None
    phone: str | None = None
    tax_id: str | None = None
    address: str | None = None
    category: str | None = None
    payment_terms: str | None = None
    source_document_id: str | None = None


class VendorUpdate(BaseModel):
    vendor_name: str | None = None
    email: str | None = None
    phone: str | None = None
    tax_id: str | None = None
    address: str | None = None
    category: str | None = None
    payment_terms: str | None = None
    source_document_id: str | None = None


class PurchaseOrderCreate(BaseModel):
    po_number: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    po_date: str | None = None
    delivery_date: str | None = None
    payment_terms: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    source_document_id: str | None = None


def _ser_vendor(row: VendorRow, duplicate: bool = False) -> dict[str, Any]:
    return {
        "vendor_id": row.vendor_id,
        "vendor_name": row.vendor_name,
        "email": row.email,
        "phone": row.phone,
        "tax_id": row.tax_id,
        "address": row.address,
        "category": row.category,
        "payment_terms": row.payment_terms,
        "source_document_id": row.source_document_id,
        "duplicate": duplicate,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _ser_po(row: PurchaseOrderRow, duplicate: bool = False) -> dict[str, Any]:
    return {
        "po_id": row.po_id,
        "po_number": row.po_number,
        "vendor": row.vendor,
        "amount": row.amount,
        "currency": row.currency,
        "po_date": row.po_date,
        "delivery_date": row.delivery_date,
        "payment_terms": row.payment_terms,
        "items": row.items or [],
        "status": row.status,
        "source_document_id": row.source_document_id,
        "duplicate": duplicate,
        "created_at": row.created_at.isoformat(),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_event(logger, SERVICE_NAME, "Procurement data product started")
    yield


app = FastAPI(title="DocAgent Procurement Data Product", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    with SessionLocal() as session:
        vendors_count = len(session.execute(select(VendorRow.vendor_id)).all())
        po_count = len(session.execute(select(PurchaseOrderRow.po_id)).all())
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "vendors_count": vendors_count,
        "purchase_orders_count": po_count,
    }


@app.get("/vendors")
def list_vendors() -> list[dict[str, Any]]:
    with SessionLocal() as session:
        rows = session.execute(select(VendorRow).order_by(VendorRow.created_at.desc())).scalars().all()
        return [_ser_vendor(r) for r in rows]


@app.post("/vendors", status_code=201)
def create_vendor(
    payload: VendorCreate,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
) -> dict[str, Any]:
    name_clean = payload.vendor_name.strip()
    with SessionLocal() as session:
        if x_idempotency_key:
            existing = session.execute(
                select(VendorRow).where(VendorRow.idempotency_key == x_idempotency_key)
            ).scalar_one_or_none()
            if existing:
                return _ser_vendor(existing, duplicate=True)

        existing_name = session.execute(
            select(VendorRow).where(VendorRow.vendor_name == name_clean)
        ).scalar_one_or_none()
        if existing_name:
            return _ser_vendor(existing_name, duplicate=True)

        row = VendorRow(
            vendor_id=f"vnd-{uuid.uuid4().hex[:10]}",
            vendor_name=name_clean,
            email=payload.email,
            phone=payload.phone,
            tax_id=payload.tax_id,
            address=payload.address,
            category=payload.category,
            payment_terms=payload.payment_terms,
            source_document_id=payload.source_document_id,
            idempotency_key=x_idempotency_key,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        log_event(
            logger,
            SERVICE_NAME,
            "Vendor created",
            document_id=payload.source_document_id,
            extra={"vendor_id": row.vendor_id},
        )
        return _ser_vendor(row, duplicate=False)


@app.get("/vendors/{vendor_id}")
def get_vendor(vendor_id: str) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(VendorRow, vendor_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Vendor '{vendor_id}' not found.")
        return _ser_vendor(row)


@app.put("/vendors/{vendor_id}")
def update_vendor(vendor_id: str, payload: VendorUpdate) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(VendorRow, vendor_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Vendor '{vendor_id}' not found.")
        for field, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(row, field, value)
        row.updated_at = datetime.now(UTC)
        session.commit()
        session.refresh(row)
        return _ser_vendor(row)


@app.get("/purchase-orders")
def list_purchase_orders() -> list[dict[str, Any]]:
    with SessionLocal() as session:
        rows = (
            session.execute(select(PurchaseOrderRow).order_by(PurchaseOrderRow.created_at.desc()))
            .scalars()
            .all()
        )
        return [_ser_po(r) for r in rows]


@app.post("/purchase-orders", status_code=201)
def create_purchase_order(
    payload: PurchaseOrderCreate,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
) -> dict[str, Any]:
    po_num = payload.po_number.strip().upper()
    with SessionLocal() as session:
        if x_idempotency_key:
            existing = session.execute(
                select(PurchaseOrderRow).where(PurchaseOrderRow.idempotency_key == x_idempotency_key)
            ).scalar_one_or_none()
            if existing:
                return _ser_po(existing, duplicate=True)

        existing_po = session.execute(
            select(PurchaseOrderRow).where(PurchaseOrderRow.po_number == po_num)
        ).scalar_one_or_none()
        if existing_po:
            return _ser_po(existing_po, duplicate=True)

        row = PurchaseOrderRow(
            po_id=f"po-{uuid.uuid4().hex[:10]}",
            po_number=po_num,
            vendor=payload.vendor.strip(),
            amount=payload.amount,
            currency=payload.currency.upper(),
            po_date=payload.po_date,
            delivery_date=payload.delivery_date,
            payment_terms=payload.payment_terms,
            items=payload.items,
            source_document_id=payload.source_document_id,
            idempotency_key=x_idempotency_key,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        log_event(
            logger,
            SERVICE_NAME,
            "Purchase order created",
            document_id=payload.source_document_id,
            extra={"po_id": row.po_id, "po_number": row.po_number},
        )
        return _ser_po(row, duplicate=False)


@app.get("/purchase-orders/{po_id}")
def get_purchase_order(po_id: str) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(PurchaseOrderRow, po_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Purchase order '{po_id}' not found.")
        return _ser_po(row)
