# Layer 4 / P2. Batch job definition and ECR repos.
# The runnable multi-container spec is workers JSON, not applied here.
# TODO(P2): switch container_properties to the three-container GPU job.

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

resource "aws_ecr_repository" "carla" {
  name = "${var.name}/carla"
}

resource "aws_ecr_repository" "stack" {
  name = "${var.name}/autonomy-stack"
}

resource "aws_ecr_repository" "sidecar" {
  name = "${var.name}/sidecar-logger"
}

resource "aws_batch_job_definition" "rerun" {
  name = "${var.name}-rerun"
  type = "container"
  container_properties = jsonencode({
    image   = "${aws_ecr_repository.carla.repository_url}:stub"
    vcpus   = 4
    memory  = 16384
    command = ["echo", "P2 GPU job stub"]
  })
}

output "job_definition" {
  value = aws_batch_job_definition.rerun.arn
}
