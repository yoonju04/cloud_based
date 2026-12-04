# Layer 2. API Gateway, EventBridge, SQS + DLQ, Step Functions.
# The ASL is the contract. This stack does not deploy the demo.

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

resource "aws_iam_role" "sfn" {
  name = "${var.name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "states.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_sfn_state_machine" "investigation" {
  name       = "${var.name}-investigation"
  role_arn   = aws_iam_role.sfn.arn
  definition = file("${path.module}/../../statemachines/investigation.asl.json")
}

resource "aws_sqs_queue" "dlq" {
  name = "${var.name}-events-dlq"
}

resource "aws_sqs_queue" "events" {
  name = "${var.name}-events"
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 5
  })
}

resource "aws_cloudwatch_event_bus" "sil" {
  name = "${var.name}-failures"
}

resource "aws_cloudwatch_event_rule" "failure" {
  name           = "failure-detected"
  event_bus_name = aws_cloudwatch_event_bus.sil.name
  event_pattern = jsonencode({
    source        = ["sil.customer"]
    "detail-type" = ["FailureDetected"]
  })
}

resource "aws_cloudwatch_event_target" "queue" {
  rule           = aws_cloudwatch_event_rule.failure.name
  event_bus_name = aws_cloudwatch_event_bus.sil.name
  arn            = aws_sqs_queue.events.arn
}

resource "aws_apigatewayv2_api" "http" {
  name          = "${var.name}-http"
  protocol_type = "HTTP"
}

resource "aws_cognito_user_pool" "users" {
  name = "${var.name}-users"
}

output "state_machine_arn" {
  value = aws_sfn_state_machine.investigation.arn
}
