#!/usr/bin/env bash
set -euo pipefail

ENDPOINT="http://localhost:4566"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
BUCKET="${S3_BUCKET:-document-intelligence}"
TOPIC_NAME="${SNS_TOPIC_NAME:-document-upload-topic}"
QUEUE_NAME="${SQS_QUEUE_NAME:-document-processing-queue}"
DLQ_NAME="${SQS_DLQ_NAME:-document-processing-dlq}"

echo "[localstack-init] Creating S3 bucket: ${BUCKET}"
awslocal s3api create-bucket --bucket "${BUCKET}" --region "${REGION}" || true

echo "[localstack-init] Creating SNS topic: ${TOPIC_NAME}"
TOPIC_ARN=$(awslocal sns create-topic --name "${TOPIC_NAME}" --query 'TopicArn' --output text)

echo "[localstack-init] Creating SQS DLQ: ${DLQ_NAME}"
DLQ_URL=$(awslocal sqs create-queue --queue-name "${DLQ_NAME}" --query 'QueueUrl' --output text)
DLQ_ARN=$(awslocal sqs get-queue-attributes --queue-url "${DLQ_URL}" --attribute-names QueueArn --query 'Attributes.QueueArn' --output text)

echo "[localstack-init] Creating SQS processing queue with redrive policy: ${QUEUE_NAME}"
REDRIVE="{\"deadLetterTargetArn\":\"${DLQ_ARN}\",\"maxReceiveCount\":\"3\"}"
QUEUE_URL=$(awslocal sqs create-queue \
  --queue-name "${QUEUE_NAME}" \
  --attributes "VisibilityTimeout=60,RedrivePolicy='${REDRIVE}'" \
  --query 'QueueUrl' --output text)
QUEUE_ARN=$(awslocal sqs get-queue-attributes --queue-url "${QUEUE_URL}" --attribute-names QueueArn --query 'Attributes.QueueArn' --output text)

echo "[localstack-init] Subscribing SQS queue to SNS topic"
awslocal sns subscribe \
  --topic-arn "${TOPIC_ARN}" \
  --protocol sqs \
  --notification-endpoint "${QUEUE_ARN}" >/dev/null

echo "[localstack-init] Ready: ${TOPIC_ARN} -> ${QUEUE_ARN} (DLQ: ${DLQ_ARN})"
