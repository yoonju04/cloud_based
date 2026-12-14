# Replaces the local Postgres (RDS), MinIO (S3) and Redis queue (SQS + DLQ).

# ---------- RDS Postgres ----------
resource "random_password" "db_master" {
  length  = 32
  special = false
}

resource "random_password" "db_app" {
  length  = 32
  special = false
}

resource "aws_db_subnet_group" "main" {
  name       = "${local.name}-db"
  subnet_ids = aws_subnet.public[*].id
}

resource "aws_db_instance" "main" {
  identifier              = "${local.name}-db"
  engine                  = "postgres"
  engine_version          = "16"
  instance_class          = var.db_instance_class
  allocated_storage       = 20
  storage_type            = "gp3"
  storage_encrypted       = true
  db_name                 = "handoff"
  username                = "handoff"
  password                = random_password.db_master.result
  db_subnet_group_name    = aws_db_subnet_group.main.name
  vpc_security_group_ids  = [aws_security_group.db.id]
  publicly_accessible     = false
  multi_az                = false
  backup_retention_period = var.db_backup_retention_days
  skip_final_snapshot     = true # demo: destroy deletes the data
  deletion_protection     = false
  apply_immediately       = true
}

locals {
  db_host = aws_db_instance.main.address
  # The table owner (creates tables and row-level security) and the app login
  # that the API and worker use, so row-level security applies to them.
  database_admin_url = "postgresql+psycopg://handoff:${random_password.db_master.result}@${local.db_host}:5432/handoff"
  database_url       = "postgresql+psycopg://handoff_app:${random_password.db_app.result}@${local.db_host}:5432/handoff"
}

resource "aws_secretsmanager_secret" "db" {
  name                    = "${local.name}/db"
  description             = "Database URLs for the handoff API and worker"
  recovery_window_in_days = 0 # demo: allow destroy + re-create with the same name
}

resource "aws_secretsmanager_secret_version" "db" {
  secret_id = aws_secretsmanager_secret.db.id
  secret_string = jsonencode({
    DATABASE_URL            = local.database_url
    DATABASE_ADMIN_URL      = local.database_admin_url
    HANDOFF_APP_DB_PASSWORD = random_password.db_app.result
  })
}

# ---------- S3 (capsules: telemetry, manifests, reports) ----------
resource "aws_s3_bucket" "capsules" {
  bucket        = "${local.name}-capsules-${local.account_id}-${var.region}"
  force_destroy = true # demo: destroy also empties the bucket
}

resource "aws_s3_bucket_public_access_block" "capsules" {
  bucket                  = aws_s3_bucket.capsules.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "capsules" {
  bucket = aws_s3_bucket.capsules.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# ---------- S3 (videos: every simulator run films itself) ----------
# Private. The API hands the browser short-lived presigned GET URLs (GET /v1/videos/{id} -> 307).
# Keys: <tenant>/cases/<case>/videos/<version>/<level>-<sim>-<id>/{video.mp4,frames.json,run.json}
#       <tenant>/runs/<scenario>/<value>/s<seed>/<level>-<sim>/<code_sha>/<id>/...   (runner uploads)
resource "aws_s3_bucket" "videos" {
  bucket        = "${local.name}-videos-${local.account_id}-${var.region}"
  force_destroy = true # demo: destroy deletes the videos
}

resource "aws_s3_bucket_public_access_block" "videos" {
  bucket                  = aws_s3_bucket.videos.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "videos" {
  bucket = aws_s3_bucket.videos.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "videos" {
  bucket = aws_s3_bucket.videos.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "videos" {
  count  = var.video_retention_days > 0 ? 1 : 0
  bucket = aws_s3_bucket.videos.id
  rule {
    id     = "expire-videos"
    status = "Enabled"
    filter {}
    expiration {
      days = var.video_retention_days
    }
  }
}

# ---------- SQS + DLQ (investigation queue) ----------
resource "aws_sqs_queue" "dlq" {
  name                      = "${local.name}-events-dlq"
  message_retention_seconds = 1209600 # 14 days
}

resource "aws_sqs_queue" "events" {
  name                       = "${local.name}-events"
  visibility_timeout_seconds = 900 # longer than one investigation (two agents x 180 s)
  receive_wait_time_seconds  = 10
  message_retention_seconds  = 345600 # 4 days

  # The worker sends a message to the DLQ itself after 3 failed attempts.
  # This redrive is the safety net for a message that crashes the worker.
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 5
  })
}

# CARLA runner token (handoff.carla_jobs): only created when var.runner_token is set.
resource "aws_secretsmanager_secret" "runner" {
  count                   = var.runner_token != "" ? 1 : 0
  name                    = "${local.name}/carla-runner"
  description             = "Shared token the CARLA runner (company PC now, AWS GPU server later) uses to claim jobs"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "runner" {
  count         = var.runner_token != "" ? 1 : 0
  secret_id     = aws_secretsmanager_secret.runner[0].id
  secret_string = var.runner_token
}
