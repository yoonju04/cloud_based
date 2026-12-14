# Layer 3. Fargate task placeholders for the log agent, slicer, and diagnosis.
# TODO: replace the print command with the real container image.

terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
}

provider "aws" {
  region                      = var.region
  access_key                  = "stub"
  secret_key                  = "stub"
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
}

variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "name" {
  type    = string
  default = "sil-handoff"
}

resource "aws_ecs_cluster" "agentic" {
  name = "${var.name}-agentic"
}

resource "aws_iam_role" "task" {
  name = "${var.name}-agent-task"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_ecs_task_definition" "slicer" {
  family                   = "${var.name}-slicer"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name      = "slicer"
    image     = "public.ecr.aws/docker/library/python:3.12-slim"
    essential = true
    command   = ["python", "-c", "print('P0 slicer placeholder')"]
  }])
}

# The agents may call only the models below, and only to run them (Converse
# is the InvokeModel action). A global inference profile can run the model in
# any region, so the foundation-model ARN has a wildcard region.
variable "bedrock_models" {
  type    = list(string)
  default = ["anthropic.claude-opus-4-6-v1", "anthropic.claude-opus-5-5"] # 4.6 is what the account can call; 5.5 once it opens
}

variable "inference_profile_prefix" {
  type        = string
  default     = "global"
  description = "global (base price) or us (processing kept in the US, about 10% more)"
}

variable "account_id" {
  type        = string
  default     = "000000000000"
  description = "the account that runs the agents; the stub provider cannot look it up"
}

resource "aws_iam_role_policy" "bedrock_invoke" {
  name = "${var.name}-bedrock-invoke"
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "InvokeApprovedModels"
      Effect = "Allow"
      Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      Resource = concat(
        [for m in var.bedrock_models : "arn:aws:bedrock:${var.region}:${var.account_id}:inference-profile/${var.inference_profile_prefix}.${m}"],
        [for m in var.bedrock_models : "arn:aws:bedrock:*::foundation-model/${m}"],
      )
    }]
  })
}

output "cluster_name" {
  value = aws_ecs_cluster.agentic.name
}
