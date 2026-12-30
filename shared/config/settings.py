from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: str = "local"
    log_level: str = "INFO"

    cloud_mode: Literal["local", "localstack", "aws"] = "local"
    textract_mode: Literal["mock", "aws"] = "mock"
    llm_mode: Literal["mock", "bedrock"] = "mock"

    aws_region: str = "us-east-1"
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_endpoint_url: str | None = None

    s3_bucket: str = "document-intelligence"
    s3_incoming_prefix: str = "incoming/"
    sns_topic_name: str = "document-upload-topic"
    sns_topic_arn: str = "arn:aws:sns:us-east-1:000000000000:document-upload-topic"
    sqs_queue_name: str = "document-processing-queue"
    sqs_queue_url: str = "http://localhost:4566/000000000000/document-processing-queue"
    sqs_dlq_name: str = "document-processing-dlq"
    sqs_dlq_url: str = "http://localhost:4566/000000000000/document-processing-dlq"
    sqs_visibility_timeout: int = 60
    sqs_max_receive_count: int = 3
    sqs_wait_time_seconds: int = 2

    local_cloud_dir: str = ".local_cloud"

    bedrock_model_id: str = "global.anthropic.claude-opus-4-8"
    bedrock_judge_model_id: str = "global.anthropic.claude-opus-4-8"
    bedrock_max_tokens: int = 4096
    bedrock_temperature: float = 0.0

    scanned_pdf_min_chars_per_page: int = 40
    eval_min_confidence: float = 0.5

    ingestion_service_url: str = "http://localhost:8001"
    processor_service_url: str = "http://localhost:8002"
    extraction_service_url: str = "http://localhost:8003"
    evaluation_service_url: str = "http://localhost:8004"
    mcp_service_url: str = "http://localhost:8005"
    hr_product_url: str = "http://localhost:8011"
    procurement_product_url: str = "http://localhost:8012"
    finance_product_url: str = "http://localhost:8013"

    mcp_internal_token: str = ""

    state_database_url: str = "sqlite:///.local_cloud/state.db"
    hr_database_url: str = "sqlite:///.local_cloud/hr.db"
    procurement_database_url: str = "sqlite:///.local_cloud/procurement.db"
    finance_database_url: str = "sqlite:///.local_cloud/finance.db"

    worker_enabled: bool = True
    worker_poll_interval_seconds: float = 0.5
    worker_concurrency: int = 4
    request_timeout_seconds: float = 30.0
    max_retry_attempts: int = 3


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
