import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Float, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.models import make_engine, make_session_factory

SERVICE_NAME = "hr-data-product"
settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)


class HRBase(DeclarativeBase):
    pass


class EmployeeRow(HRBase):
    __tablename__ = "employees"

    employee_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    email: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    department: Mapped[str | None] = mapped_column(String(128), nullable=True)
    role: Mapped[str | None] = mapped_column(String(128), nullable=True)
    joining_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    salary: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True, default="INR")
    location: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_document_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )


engine = make_engine(settings.hr_database_url, schema="hr")
HRBase.metadata.create_all(engine)
SessionLocal = make_session_factory(engine)


class EmployeeCreate(BaseModel):
    name: str = Field(..., min_length=1)
    email: str = Field(..., min_length=3)
    phone: str | None = None
    department: str | None = None
    role: str | None = None
    joining_date: str | None = None
    salary: float | None = Field(default=None, ge=0)
    currency: str | None = "INR"
    location: str | None = None
    tax_id: str | None = None
    source_document_id: str | None = None


class EmployeeUpdate(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    department: str | None = None
    role: str | None = None
    joining_date: str | None = None
    salary: float | None = Field(default=None, ge=0)
    currency: str | None = None
    location: str | None = None
    tax_id: str | None = None
    source_document_id: str | None = None


def _serialize(row: EmployeeRow, duplicate: bool = False) -> dict[str, Any]:
    return {
        "employee_id": row.employee_id,
        "name": row.name,
        "email": row.email,
        "phone": row.phone,
        "department": row.department,
        "role": row.role,
        "joining_date": row.joining_date,
        "salary": row.salary,
        "currency": row.currency,
        "location": row.location,
        "tax_id": row.tax_id,
        "source_document_id": row.source_document_id,
        "duplicate": duplicate,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_event(logger, SERVICE_NAME, "HR data product started")
    yield


app = FastAPI(title="DocAgent HR Data Product", version="0.1.0", lifespan=lifespan)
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
        count = len(session.execute(select(EmployeeRow.employee_id)).all())
    return {"service": SERVICE_NAME, "status": "ok", "employees_count": count}


@app.get("/employees")
def list_employees() -> list[dict[str, Any]]:
    with SessionLocal() as session:
        rows = session.execute(select(EmployeeRow).order_by(EmployeeRow.created_at.desc())).scalars().all()
        return [_serialize(r) for r in rows]


@app.post("/employees", status_code=201)
def create_employee(
    payload: EmployeeCreate,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
) -> dict[str, Any]:
    email_norm = payload.email.strip().lower()
    with SessionLocal() as session:
        if x_idempotency_key:
            existing = session.execute(
                select(EmployeeRow).where(EmployeeRow.idempotency_key == x_idempotency_key)
            ).scalar_one_or_none()
            if existing:
                return _serialize(existing, duplicate=True)

        existing_email = session.execute(
            select(EmployeeRow).where(EmployeeRow.email == email_norm)
        ).scalar_one_or_none()
        if existing_email:
            return _serialize(existing_email, duplicate=True)

        row = EmployeeRow(
            employee_id=f"emp-{uuid.uuid4().hex[:10]}",
            name=payload.name.strip(),
            email=email_norm,
            phone=payload.phone,
            department=payload.department,
            role=payload.role,
            joining_date=payload.joining_date,
            salary=payload.salary,
            currency=payload.currency or "INR",
            location=payload.location,
            tax_id=payload.tax_id,
            source_document_id=payload.source_document_id,
            idempotency_key=x_idempotency_key,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        log_event(
            logger,
            SERVICE_NAME,
            "Employee created",
            document_id=payload.source_document_id,
            extra={"employee_id": row.employee_id},
        )
        return _serialize(row, duplicate=False)


@app.get("/employees/{employee_id}")
def get_employee(employee_id: str) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(EmployeeRow, employee_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Employee '{employee_id}' not found.")
        return _serialize(row)


@app.put("/employees/{employee_id}")
def update_employee(employee_id: str, payload: EmployeeUpdate) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(EmployeeRow, employee_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Employee '{employee_id}' not found.")
        for field, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(row, field, value.strip().lower() if field == "email" else value)
        row.updated_at = datetime.now(UTC)
        session.commit()
        session.refresh(row)
        return _serialize(row)
