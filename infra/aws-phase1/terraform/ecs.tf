# ECS Fargate: containers without managing servers.
# api    = python -m handoff.api    (was the "api" service in pipeline/docker-compose.yml)
# worker = python -m handoff.worker (was "worker")
# web    = Next.js UI               (was "npm run dev" in apps/web)

resource "aws_ecs_cluster" "main" {
  name = local.name
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/${local.name}"
  retention_in_days = var.log_retention_days
}

locals {
  pipeline_image = "${aws_ecr_repository.pipeline.repository_url}:${var.image_tag}"
  web_image      = "${aws_ecr_repository.web.repository_url}:${var.image_tag}"

  app_environment = [for k, v in {
    PORT                  = "8080"
    HANDOFF_TENANT        = "demo"
    HANDOFF_QUEUE_BACKEND = "sqs"
    SQS_QUEUE_URL         = aws_sqs_queue.events.url
    SQS_DLQ_URL           = aws_sqs_queue.dlq.url
    SQS_WAIT_SECONDS      = "10"
    HANDOFF_OBJECT_STORE  = "s3"
    S3_BUCKET             = aws_s3_bucket.capsules.bucket
    HANDOFF_VIDEO_BUCKET  = aws_s3_bucket.videos.bucket
    HANDOFF_RENDER_VIDEOS = var.render_videos ? "auto" : "off"
    S3_REGION             = var.region
    AWS_REGION            = var.region
    HANDOFF_LLM_PROVIDER  = var.llm_provider
    BEDROCK_MODEL_ID      = var.bedrock_model_id
    BEDROCK_REGION        = var.bedrock_region != "" ? var.bedrock_region : var.region
    HANDOFF_SIM_BACKEND   = "python"
  } : { name = k, value = v }]

  app_secrets = [for key in ["DATABASE_URL", "DATABASE_ADMIN_URL", "HANDOFF_APP_DB_PASSWORD"] : {
    name      = key
    valueFrom = "${aws_secretsmanager_secret.db.arn}:${key}::"
  }]

  # Only the API checks the CARLA runner token.
  runner_secrets = [for s in aws_secretsmanager_secret.runner : { name = "HANDOFF_RUNNER_TOKEN", valueFrom = s.arn }]

  logs = {
    for svc in ["api", "worker", "web"] : svc => {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.app.name
        awslogs-region        = var.region
        awslogs-stream-prefix = svc
      }
    }
  }
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${local.name}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.api_cpu
  memory                   = var.api_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name             = "api"
    image            = local.pipeline_image
    essential        = true
    command          = ["python", "-m", "handoff.api"]
    portMappings     = [{ containerPort = 8080, protocol = "tcp" }]
    environment      = local.app_environment
    secrets          = concat(local.app_secrets, local.runner_secrets)
    logConfiguration = local.logs["api"]
  }])
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${local.name}-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.worker_cpu
  memory                   = var.worker_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name             = "worker"
    image            = local.pipeline_image
    essential        = true
    command          = ["python", "-m", "handoff.worker"]
    environment      = local.app_environment
    secrets          = local.app_secrets
    logConfiguration = local.logs["worker"]
    stopTimeout      = 30
  }])
}

resource "aws_ecs_task_definition" "web" {
  family                   = "${local.name}-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.web_cpu
  memory                   = var.web_memory
  execution_role_arn       = aws_iam_role.execution.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name             = "web"
    image            = local.web_image
    essential        = true
    portMappings     = [{ containerPort = 3000, protocol = "tcp" }]
    environment      = [{ name = "PORT", value = "3000" }, { name = "HOSTNAME", value = "0.0.0.0" }]
    logConfiguration = local.logs["web"]
  }])
}

locals {
  services = {
    api = {
      task_definition = aws_ecs_task_definition.api.arn
      target_group    = aws_lb_target_group.api.arn
      port            = 8080
    }
    worker = {
      task_definition = aws_ecs_task_definition.worker.arn
      target_group    = null
      port            = null
    }
    web = {
      task_definition = aws_ecs_task_definition.web.arn
      target_group    = aws_lb_target_group.web.arn
      port            = 3000
    }
  }
}

resource "aws_ecs_service" "app" {
  for_each = local.services

  name                   = each.key
  cluster                = aws_ecs_cluster.main.id
  task_definition        = each.value.task_definition
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = each.key != "web"

  # API startup creates the tables; give it time before ALB health checks count.
  health_check_grace_period_seconds = each.value.target_group == null ? null : 120

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = true # no NAT gateway: the public IP is how tasks reach AWS APIs
  }

  dynamic "load_balancer" {
    for_each = each.value.target_group == null ? [] : [each.value]
    content {
      target_group_arn = load_balancer.value.target_group
      container_name   = each.key
      container_port   = load_balancer.value.port
    }
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = false
  }

  # The secret's value is written only after RDS exists (it holds the DB
  # address); a task started before that fails with "can't find the specified
  # secret value for staging label: AWSCURRENT".
  depends_on = [aws_lb_listener_rule.api, aws_iam_role_policy.execution_secrets, aws_secretsmanager_secret_version.db, aws_secretsmanager_secret_version.runner]
}
