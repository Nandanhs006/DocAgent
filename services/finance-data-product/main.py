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

SERVICE_NAME = "finance-data-product"
settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)


class FinanceBase(DeclarativeBase):
    pass


class InvoiceRow(FinanceBase):
    __tablename__ = "invoices"

    invoice_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    invoice_number: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    vendor: Mapped[str] = mapped_column(String(256))
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    invoice_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    due_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tax_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    po_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    vendor_address: Mapped[str | None] = mapped_column(String(512), nullable=True)
    line_items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="PENDING_PAYMENT")
    source_document_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )


class ExpenseRow(FinanceBase):
    __tablename__ = "expenses"

    expense_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    expense_reference: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    vendor: Mapped[str] = mapped_column(String(256))
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    category: Mapped[str] = mapped_column(String(128), default="general")
    expense_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_document_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


engine = make_engine(settings.finance_database_url, schema="finance")
FinanceBase.metadata.create_all(engine)
SessionLocal = make_session_factory(engine)


class InvoiceCreate(BaseModel):
    invoice_number: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    invoice_date: str | None = None
    due_date: str | None = None
    tax_amount: float | None = Field(default=None, ge=0)
    po_reference: str | None = None
    vendor_address: str | None = None
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    source_document_id: str | None = None


class InvoiceUpdate(BaseModel):
    vendor: str | None = None
    amount: float | None = Field(default=None, gt=0)
    currency: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    tax_amount: float | None = Field(default=None, ge=0)
    po_reference: str | None = None
    status: str | None = None
    vendor_address: str | None = None
    source_document_id: str | None = None


class ExpenseCreate(BaseModel):
    expense_reference: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    category: str = "general"
    expense_date: str | None = None
    description: str | None = None
    source_document_id: str | None = None


def _ser_invoice(row: InvoiceRow, duplicate: bool = False) -> dict[str, Any]:
    return {
        "invoice_id": row.invoice_id,
        "invoice_number": row.invoice_number,
        "vendor": row.vendor,
        "amount": row.amount,
        "currency": row.currency,
        "invoice_date": row.invoice_date,
        "due_date": row.due_date,
        "tax_amount": row.tax_amount,
        "po_reference": row.po_reference,
        "vendor_address": row.vendor_address,
        "line_items": row.line_items or [],
        "status": row.status,
        "source_document_id": row.source_document_id,
        "duplicate": duplicate,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _ser_expense(row: ExpenseRow, duplicate: bool = False) -> dict[str, Any]:
    return {
        "expense_id": row.expense_id,
        "expense_reference": row.expense_reference,
        "vendor": row.vendor,
        "amount": row.amount,
        "currency": row.currency,
        "category": row.category,
        "expense_date": row.expense_date,
        "description": row.description,
        "source_document_id": row.source_document_id,
        "duplicate": duplicate,
        "created_at": row.created_at.isoformat(),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_event(logger, SERVICE_NAME, "Finance data product started")
    yield


app = FastAPI(title="DocAgent Finance Data Product", version="0.1.0", lifespan=lifespan)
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
        inv_count = len(session.execute(select(InvoiceRow.invoice_id)).all())
        exp_count = len(session.execute(select(ExpenseRow.expense_id)).all())
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "invoices_count": inv_count,
        "expenses_count": exp_count,
    }


@app.get("/invoices")
def list_invoices() -> list[dict[str, Any]]:
    with SessionLocal() as session:
        rows = session.execute(select(InvoiceRow).order_by(InvoiceRow.created_at.desc())).scalars().all()
        return [_ser_invoice(r) for r in rows]


@app.post("/invoices", status_code=201)
def create_invoice(
    payload: InvoiceCreate,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
) -> dict[str, Any]:
    inv_num = payload.invoice_number.strip().upper()
    with SessionLocal() as session:
        if x_idempotency_key:
            existing = session.execute(
                select(InvoiceRow).where(InvoiceRow.idempotency_key == x_idempotency_key)
            ).scalar_one_or_none()
            if existing:
                return _ser_invoice(existing, duplicate=True)

        existing_inv = session.execute(
            select(InvoiceRow).where(InvoiceRow.invoice_number == inv_num)
        ).scalar_one_or_none()
        if existing_inv:
            return _ser_invoice(existing_inv, duplicate=True)

        row = InvoiceRow(
            invoice_id=f"inv-{uuid.uuid4().hex[:10]}",
            invoice_number=inv_num,
            vendor=payload.vendor.strip(),
            amount=payload.amount,
            currency=payload.currency.upper(),
            invoice_date=payload.invoice_date,
            due_date=payload.due_date,
            tax_amount=payload.tax_amount,
            po_reference=payload.po_reference,
            vendor_address=payload.vendor_address,
            line_items=payload.line_items,
            source_document_id=payload.source_document_id,
            idempotency_key=x_idempotency_key,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        log_event(
            logger,
            SERVICE_NAME,
            "Invoice created",
            document_id=payload.source_document_id,
            extra={"invoice_id": row.invoice_id, "invoice_number": row.invoice_number},
        )
        return _ser_invoice(row, duplicate=False)


@app.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: str) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(InvoiceRow, invoice_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Invoice '{invoice_id}' not found.")
        return _ser_invoice(row)


@app.put("/invoices/{invoice_id}")
def update_invoice(invoice_id: str, payload: InvoiceUpdate) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(InvoiceRow, invoice_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Invoice '{invoice_id}' not found.")
        for field, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(row, field, value)
        row.updated_at = datetime.now(UTC)
        session.commit()
        session.refresh(row)
        return _ser_invoice(row)


@app.get("/expenses")
def list_expenses() -> list[dict[str, Any]]:
    with SessionLocal() as session:
        rows = session.execute(select(ExpenseRow).order_by(ExpenseRow.created_at.desc())).scalars().all()
        return [_ser_expense(r) for r in rows]


@app.post("/expenses", status_code=201)
def record_expense(
    payload: ExpenseCreate,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
) -> dict[str, Any]:
    ref = payload.expense_reference.strip().upper()
    with SessionLocal() as session:
        if x_idempotency_key:
            existing = session.execute(
                select(ExpenseRow).where(ExpenseRow.idempotency_key == x_idempotency_key)
            ).scalar_one_or_none()
            if existing:
                return _ser_expense(existing, duplicate=True)

        existing_ref = session.execute(
            select(ExpenseRow).where(ExpenseRow.expense_reference == ref)
        ).scalar_one_or_none()
        if existing_ref:
            return _ser_expense(existing_ref, duplicate=True)

        row = ExpenseRow(
            expense_id=f"exp-{uuid.uuid4().hex[:10]}",
            expense_reference=ref,
            vendor=payload.vendor.strip(),
            amount=payload.amount,
            currency=payload.currency.upper(),
            category=payload.category,
            expense_date=payload.expense_date,
            description=payload.description,
            source_document_id=payload.source_document_id,
            idempotency_key=x_idempotency_key,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        log_event(
            logger,
            SERVICE_NAME,
            "Expense recorded",
            document_id=payload.source_document_id,
            extra={"expense_id": row.expense_id, "expense_reference": row.expense_reference},
        )
        return _ser_expense(row, duplicate=False)


@app.get("/expenses/{expense_id}")
def get_expense(expense_id: str) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(ExpenseRow, expense_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Expense '{expense_id}' not found.")
        return _ser_expense(row)
