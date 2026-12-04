# Layer 5. RDS Postgres, per-tenant-style KMS, S3 lifecycle, CloudTrail.
# One CMK is the demo. P3 is one CMK per customer.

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

variable "db_password" {
  type      = string
  default   = "change-me"
  sensitive = true
}

resource "aws_kms_key" "tenant" {
  description         = "Demo CMK. TODO(P3): one CMK per tenant."
  enable_key_rotation = true
}

resource "aws_kms_alias" "tenant" {
  name          = "alias/${var.name}-tenant-demo"
  target_key_id = aws_kms_key.tenant.key_id
}

resource "aws_vpc" "main" {
  cidr_block = "10.40.0.0/16"
}

resource "aws_subnet" "a" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.40.1.0/24"
  availability_zone = "${var.region}a"
}

resource "aws_subnet" "b" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.40.2.0/24"
  availability_zone = "${var.region}b"
}

resource "aws_db_subnet_group" "meta" {
  name       = "${var.name}-meta"
  subnet_ids = [aws_subnet.a.id, aws_subnet.b.id]
}

resource "aws_security_group" "db" {
  name   = "${var.name}-db"
  vpc_id = aws_vpc.main.id
}

resource "aws_db_instance" "meta" {
  identifier             = "${var.name}-meta"
  engine                 = "postgres"
  engine_version         = "16"
  instance_class         = "db.t4g.micro"
  allocated_storage      = 20
  db_name                = "sil"
  username               = "sil"
  password               = var.db_password
  db_subnet_group_name   = aws_db_subnet_group.meta.name
  vpc_security_group_ids = [aws_security_group.db.id]
  multi_az               = true
  storage_encrypted      = true
  kms_key_id             = aws_kms_key.tenant.arn
  skip_final_snapshot    = true
}

resource "aws_s3_bucket" "capsules" {
  bucket_prefix = "sil-capsules-"
}

resource "aws_s3_bucket_versioning" "capsules" {
  bucket = aws_s3_bucket.capsules.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "capsules" {
  bucket = aws_s3_bucket.capsules.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.tenant.arn
    }
  }
}

resource "aws_s3_bucket_public_access_block" "capsules" {
  bucket                  = aws_s3_bucket.capsules.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "capsules" {
  bucket = aws_s3_bucket.capsules.id
  rule {
    id     = "glacier-ir-30d"
    status = "Enabled"
    filter {}
    transition {
      days          = 30
      storage_class = "GLACIER_IR"
    }
  }
}

resource "aws_s3_bucket" "trail" {
  bucket_prefix = "sil-trail-"
}

resource "aws_s3_bucket_policy" "trail" {
  bucket = aws_s3_bucket.trail.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AWSCloudTrailAclCheck"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = "s3:GetBucketAcl"
        Resource  = aws_s3_bucket.trail.arn
      },
      {
        Sid       = "AWSCloudTrailWrite"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.trail.arn}/AWSLogs/*"
        Condition = { StringEquals = { "s3:x-amz-acl" = "bucket-owner-full-control" } }
      }
    ]
  })
}

resource "aws_cloudtrail" "audit" {
  name                          = "${var.name}-audit"
  s3_bucket_name                = aws_s3_bucket.trail.id
  include_global_service_events = true
  is_multi_region_trail         = true
  enable_log_file_validation    = true
  depends_on                    = [aws_s3_bucket_policy.trail]
}

output "capsule_bucket" {
  value = aws_s3_bucket.capsules.bucket
}
