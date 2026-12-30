locals {
  name_prefix = "${var.project_name}-${var.environment}"
  services = [
    "ingestion-service",
    "document-processing-service",
    "extraction-service",
    "evaluation-service",
    "mcp-service",
    "hr-data-product",
    "procurement-data-product",
    "finance-data-product",
    "dashboard",
  ]
}

data "aws_caller_identity" "current" {}

# --- S3 Ingestion Bucket (private, encrypted) ---
resource "aws_s3_bucket" "documents" {
  bucket = "${local.name_prefix}-documents-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "documents" {
  bucket = aws_s3_bucket.documents.id
  versioning_configuration {
    status = "Enabled"
  }
}

# --- SNS Topic (Fan-out) ---
resource "aws_sns_topic" "document_upload" {
  name = "${local.name_prefix}-document-upload-topic"
}

resource "aws_sns_topic_policy" "allow_s3" {
  arn = aws_sns_topic.document_upload.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "SNS:Publish"
      Resource  = aws_sns_topic.document_upload.arn
      Condition = {
        ArnLike = {
          "aws:SourceArn" = aws_s3_bucket.documents.arn
        }
      }
    }]
  })
}

resource "aws_s3_bucket_notification" "upload_event" {
  bucket = aws_s3_bucket.documents.id
  topic {
    topic_arn     = aws_sns_topic.document_upload.arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "incoming/"
  }
  depends_on = [aws_sns_topic_policy.allow_s3]
}

# --- SQS Processing Queue + DLQ ---
resource "aws_sqs_queue" "processing_dlq" {
  name                      = "${local.name_prefix}-document-processing-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "processing" {
  name                       = "${local.name_prefix}-document-processing-queue"
  visibility_timeout_seconds = var.sqs_visibility_timeout
  message_retention_seconds  = 345600
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.processing_dlq.arn
    maxReceiveCount     = var.sqs_max_receive_count
  })
}

resource "aws_sqs_queue_policy" "allow_sns" {
  queue_url = aws_sqs_queue.processing.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "sns.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.processing.arn
      Condition = {
        ArnEquals = {
          "aws:SourceArn" = aws_sns_topic.document_upload.arn
        }
      }
    }]
  })
}

resource "aws_sns_topic_subscription" "processing_queue" {
  topic_arn = aws_sns_topic.document_upload.arn
  protocol  = "sqs"
  endpoint  = aws_sqs_queue.processing.arn
}

# --- ECR Repositories ---
resource "aws_ecr_repository" "services" {
  for_each             = toset(local.services)
  name                 = "${local.name_prefix}/${each.key}"
  image_tag_mutability = "MUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }
}

# --- CloudWatch Log Groups ---
resource "aws_cloudwatch_log_group" "services" {
  for_each          = toset(local.services)
  name              = "/ecs/${local.name_prefix}/${each.key}"
  retention_in_days = 14
}

# --- ECS Fargate Cluster ---
resource "aws_ecs_cluster" "main" {
  name = "${local.name_prefix}-cluster"
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

# --- Least-Privilege IAM Roles ---
data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ecs_execution" {
  name               = "${local.name_prefix}-ecs-execution-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "ecs_execution_default" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role" "ingestion_task" {
  name               = "${local.name_prefix}-ingestion-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "ingestion_policy" {
  role = aws_iam_role.ingestion_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject", "s3:HeadObject"]
        Resource = "${aws_s3_bucket.documents.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = aws_sns_topic.document_upload.arn
      },
    ]
  })
}

resource "aws_iam_role" "processor_task" {
  name               = "${local.name_prefix}-processor-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "processor_policy" {
  role = aws_iam_role.processor_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:HeadObject"]
        Resource = "${aws_s3_bucket.documents.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility", "sqs:GetQueueAttributes"]
        Resource = [aws_sqs_queue.processing.arn, aws_sqs_queue.processing_dlq.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["textract:AnalyzeDocument", "textract:StartDocumentAnalysis", "textract:GetDocumentAnalysis"]
        Resource = "*"
      },
    ]
  })
}

resource "aws_iam_role" "bedrock_task" {
  name               = "${local.name_prefix}-bedrock-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "bedrock_policy" {
  role = aws_iam_role.bedrock_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        Resource = [
          "arn:aws:bedrock:*::foundation-model/anthropic.claude-opus-4-8*",
          "arn:aws:bedrock:${var.aws_region}:${data.aws_caller_identity.current.account_id}:inference-profile/*anthropic.claude-opus-4-8*",
        ]
      }
    ]
  })
}

# --- RDS PostgreSQL (multi-schema: state, hr, procurement, finance) ---
resource "aws_db_subnet_group" "main" {
  name       = "${local.name_prefix}-db-subnets"
  subnet_ids = var.private_subnet_ids
}

resource "aws_security_group" "rds" {
  name   = "${local.name_prefix}-rds-sg"
  vpc_id = var.vpc_id

  ingress {
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_instance" "postgres" {
  identifier             = "${local.name_prefix}-postgres"
  engine                 = "postgres"
  engine_version         = "16"
  instance_class         = "db.t4g.micro"
  allocated_storage      = 20
  storage_encrypted      = true
  db_name                = "docagent"
  username               = var.db_username
  password               = var.db_password
  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  skip_final_snapshot    = var.environment != "prod"
  publicly_accessible    = false
}
