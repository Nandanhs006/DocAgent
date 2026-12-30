# DocAgent

Event-driven document intelligence pipeline built with FastAPI microservices, S3/SNS/SQS async queuing, Textract + native extraction, Claude Opus 4.8 on Amazon Bedrock, deterministic + judge-based evaluation, a standalone MCP router, and three isolated domain data products (`HR Onboarding`, `Procurement`, `Finance`).

## Architecture

```mermaid
flowchart LR
    U[User / Dashboard] -->|POST /documents| ING[ingestion-service :8001]
    ING -->|PutObject| S3[(Amazon S3)]
    ING -->|ObjectCreated| SNS((SNS: document-upload-topic))
    SNS --> SQS[[SQS: document-processing-queue]]
    SQS -. maxReceiveCount=3 .-> DLQ[[SQS: document-processing-dlq]]

    SQS --> PROC[document-processing-service :8002]
    PROC -->|Text PDF / DOCX| NAT[Native Parser]
    PROC -->|Scanned PDF / Image| TEX[AWS Textract]
    NAT --> NORM[NormalizedDocument]
    TEX --> NORM

    NORM --> EXT[extraction-service :8003]
    EXT --> BED[Bedrock: Claude Opus 4.8]
    BED --> EVAL[evaluation-service :8004]
    EVAL -->|Valid| MCPC[MCP Client]
    EVAL -->|Invalid| FAIL[FAILED_VALIDATION]

    MCPC -->|Streamable HTTP /mcp| MCP[mcp-service :8005]
    MCP --> HR[hr-data-product :8011]
    MCP --> PR[procurement-data-product :8012]
    MCP --> FI[finance-data-product :8013]
```

## Services

| Service | Port | Responsibility |
| --- | --- | --- |
| `ingestion-service` | `8001` | Uploads raw files to S3, emits SNS `ObjectCreated` events, exposes status/result APIs. |
| `document-processing-service` | `8002` | Async SQS worker, PDF scanned-vs-text detection, native/Textract extraction, retry/DLQ handling. |
| `extraction-service` | `8003` | Calls Bedrock Claude Opus 4.8 (or local content heuristic) for classification & structured extraction; hosts the MCP client router. |
| `evaluation-service` | `8004` | Schema checks, field-level deterministic comparison, and LLM-as-a-Judge grounding verification. |
| `mcp-service` | `8005` | Standalone MCP Streamable HTTP server (`/mcp`) enforcing tool allowlists, Pydantic schemas, business rules, domain permissions, and idempotency before hitting data product REST APIs. |
| `hr-data-product` | `8011` | Independent HR API (`employees`) with its own `hr` schema. |
| `procurement-data-product` | `8012` | Independent Procurement API (`vendors`, `purchase-orders`) with its own `procurement` schema. |
| `finance-data-product` | `8013` | Independent Finance API (`invoices`, `expenses`) with its own `finance` schema. |
| `dashboard` | `3000` | Next.js pipeline monitor: upload dropzone, queue/DLQ KPIs, per-document stage trace. |

## Stack

- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, httpx, boto3
- **Extraction:** `pypdf`, `python-docx`, Pillow, Amazon Textract (`TABLES`, `FORMS`, `LAYOUT`)
- **Reasoning & Tooling:** Amazon Bedrock (`global.anthropic.claude-opus-4-8`), MCP 2.x (`MCPServer` over Streamable HTTP)
- **Messaging & Storage:** Amazon S3, SNS fan-out, SQS + DLQ (LocalStack for Docker, atomic file-backed broker for zero-dependency local runs)
- **Data:** PostgreSQL 16 (isolated schemas: `state`, `hr`, `procurement`, `finance`; SQLite files locally)
- **Infra:** Docker Compose, Terraform (`infrastructure/terraform/`)
- **UI:** Next.js 15, React 19, TypeScript

## Repo Layout

```text
services/           8 independent FastAPI microservices
shared/             Pydantic schemas, config, JSON logger, storage/bus/state adapters
dashboard/          Next.js App Router dashboard
infrastructure/     Terraform IaC + LocalStack/Postgres init scripts
evaluations/        Dataset, expected JSONs, runner, generated reports
documents/          Sample PDFs/DOCX/PNGs + validation edge cases
scripts/            Sample generator, local launcher, demo uploader
tests/              Unit, integration, and end-to-end pytest suites
```

## Quick Start (No Docker Needed)

```bash
uv venv --python 3.12 .venv
uv pip install -e ".[dev]" --python .venv/Scripts/python.exe
.venv/Scripts/python.exe scripts/generate_samples.py
.venv/Scripts/python.exe scripts/run_local.py
```

In a second terminal, push sample documents through the async pipeline:

```bash
.venv/Scripts/python.exe scripts/demo_pipeline.py
```

Run the dashboard:

```bash
cd dashboard && npm install && npm run dev
```

Open `http://localhost:3000`.

## Running with Docker Compose (Postgres + LocalStack)

```bash
cp .env.example .env
docker compose up --build
```

LocalStack automatically creates:
- S3 bucket `document-intelligence`
- SNS topic `document-upload-topic`
- SQS queue `document-processing-queue` (visibility timeout `60s`, `maxReceiveCount=3`)
- SQS DLQ `document-processing-dlq`

## Switching to Real AWS (Textract + Bedrock Claude Opus 4.8)

Set these environment variables (or configure IAM task roles in ECS):

```bash
CLOUD_MODE=aws
TEXTRACT_MODE=aws
LLM_MODE=bedrock
AWS_REGION=us-east-1
BEDROCK_MODEL_ID=global.anthropic.claude-opus-4-8
BEDROCK_JUDGE_MODEL_ID=global.anthropic.claude-opus-4-8
```

Never hardcode AWS keys or DB passwords in code or committed files.

## MCP Safety Boundary

The model never touches a database directly. Every downstream write passes through `mcp-service`:

1. Tool allowlist (`create_employee`, `update_employee`, `get_employee`, `create_vendor`, `update_vendor`, `create_purchase_order`, `get_vendor`, `create_invoice`, `update_invoice`, `record_expense`, `get_invoice`)
2. Domain permission check (e.g., an `hr_onboarding` doc cannot invoke `create_invoice`)
3. Strict Pydantic input schema validation
4. Business rules (positive amount, supported ISO currency, valid email, `tax_amount <= amount`)
5. Idempotency check (`document_id + content_hash` and business key hash)
6. Audit logging -> HTTP call to target data product API

## Tests & Evaluations

```bash
# Unit, integration, and end-to-end tests
.venv/Scripts/python.exe -m pytest -v

# Run evaluation suite (writes evaluations/reports/latest_report.{json,md})
.venv/Scripts/python.exe evaluations/runners/run_eval.py
```

Reports explicitly tag `llm_mode` and `judge_mode` so offline heuristic/rubric runs are never confused with live Bedrock Claude Opus 4.8 runs.

## Terraform Deployment

```bash
cd infrastructure/terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform plan
terraform apply
```

Provisions private encrypted S3 bucket, SNS topic + S3 notification policy, SQS queue + DLQ with redrive policy, ECR repos, CloudWatch log groups, ECS Fargate cluster, least-privilege IAM roles (S3/SNS/SQS/Textract/Bedrock), and private RDS PostgreSQL 16.

## Troubleshooting

- **Docker daemon unavailable locally:** Use `scripts/run_local.py` — `CLOUD_MODE=local` runs the exact same S3/SNS/SQS/DLQ contract on `.local_cloud/`.
- **Scanned PDFs in offline mode:** `LocalTextractAdapter` uses Tesseract if installed on `PATH`, or reads the sample generator's embedded OCR layer. Set `TEXTRACT_MODE=aws` for arbitrary scanned files.
- **MCP 401 errors:** Ensure `MCP_INTERNAL_TOKEN` matches across `extraction-service` and `mcp-service` (leave empty for local dev).
