output "app_url" {
  description = "Open this in a browser (the web UI; /v1/* is the API)."
  value       = "http://${aws_lb.main.dns_name}"
}

output "ecr_pipeline_url" {
  value = aws_ecr_repository.pipeline.repository_url
}

output "ecr_web_url" {
  value = aws_ecr_repository.web.repository_url
}

output "ecs_cluster" {
  value = aws_ecs_cluster.main.name
}

output "ecs_services" {
  value = [for name, svc in aws_ecs_service.app : svc.name]
}

output "s3_bucket" {
  value = aws_s3_bucket.capsules.bucket
}

output "video_bucket" {
  value = aws_s3_bucket.videos.bucket
}

output "sqs_queue_url" {
  value = aws_sqs_queue.events.url
}

output "sqs_dlq_url" {
  value = aws_sqs_queue.dlq.url
}

output "log_group" {
  value = aws_cloudwatch_log_group.app.name
}

output "region" {
  value = var.region
}
