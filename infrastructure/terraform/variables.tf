variable "project_name" {
  type    = string
  default = "docagent"
}

variable "environment" {
  type    = string
  default = "dev"
}

variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "bedrock_model_id" {
  type    = string
  default = "global.anthropic.claude-opus-4-8"
}

variable "sqs_visibility_timeout" {
  type    = number
  default = 60
}

variable "sqs_max_receive_count" {
  type    = number
  default = 3
}

variable "vpc_id" {
  type        = string
  description = "VPC ID where ECS Fargate services and RDS run."
}

variable "private_subnet_ids" {
  type        = list(string)
  description = "Private subnet IDs for ECS tasks and RDS."
}

variable "db_username" {
  type    = string
  default = "docagent"
}

variable "db_password" {
  type      = string
  sensitive = true
}
