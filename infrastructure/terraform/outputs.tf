output "s3_bucket_name" {
  value = aws_s3_bucket.documents.id
}

output "sns_topic_arn" {
  value = aws_sns_topic.document_upload.arn
}

output "sqs_processing_queue_url" {
  value = aws_sqs_queue.processing.url
}

output "sqs_dlq_url" {
  value = aws_sqs_queue.processing_dlq.url
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "ecr_repository_urls" {
  value = { for k, r in aws_ecr_repository.services : k => r.repository_url }
}

output "rds_endpoint" {
  value = aws_db_instance.postgres.endpoint
}
