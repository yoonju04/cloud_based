variable "region" {
  description = "AWS region. us-east-2 is where the team checked Bedrock model access."
  type        = string
  default     = "us-east-2"
}

variable "project" {
  description = "Name prefix for every resource (lowercase letters, digits, '-')."
  type        = string
  default     = "handoff"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.project))
    error_message = "project must be 2-21 lowercase letters, digits or '-', starting with a letter."
  }
}

variable "image_tag" {
  description = "Tag of the pipeline and web images in ECR. scripts/deploy sets it to the git commit."
  type        = string
  default     = "latest"
}

variable "llm_provider" {
  description = "HANDOFF_LLM_PROVIDER for the investigation agents: bedrock or mock (offline, no model call)."
  type        = string
  default     = "bedrock"

  validation {
    condition     = contains(["bedrock", "mock"], var.llm_provider)
    error_message = "llm_provider must be bedrock or mock."
  }
}

variable "bedrock_model_id" {
  description = "Bedrock model or inference profile ID. Check the exact ID in the Bedrock console (Model catalog)."
  type        = string
  default     = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "bedrock_region" {
  description = "Region for Bedrock calls. Empty means the same as region."
  type        = string
  default     = ""
}

variable "allowed_cidrs" {
  description = "Who may open the web page (ALB port 80), e.g. [\"203.0.113.7/32\"]. Required: there is no HTTPS or login, so the page must not be open to everyone."
  type        = list(string)

  validation {
    condition     = length(var.allowed_cidrs) > 0 && alltrue([for c in var.allowed_cidrs : can(cidrhost(c, 0)) && !endswith(c, "/0")])
    error_message = "allowed_cidrs must list your own IP ranges such as \"203.0.113.7/32\"; 0.0.0.0/0 (everyone) is not allowed."
  }
}

variable "db_instance_class" {
  description = "RDS instance size. db.t4g.micro is the smallest (free-tier eligible)."
  type        = string
  default     = "db.t4g.micro"
}

variable "db_backup_retention_days" {
  description = "RDS automated backup days. 0 turns backups off (cheapest; fine for a demo)."
  type        = number
  default     = 1
}

# The API and the worker film esmini videos on CPU (Xvfb + Mesa + ffmpeg): 1 vCPU / 2 GB each
# (was 0.5 vCPU / 1 GB).
variable "api_cpu" {
  type    = number
  default = 1024
}

variable "api_memory" {
  type    = number
  default = 2048
}

variable "worker_cpu" {
  type    = number
  default = 1024
}

variable "worker_memory" {
  type    = number
  default = 2048
}

variable "render_videos" {
  description = "Film every case and server rerun on esmini inside the API/worker containers (no GPU needed)."
  type        = bool
  default     = true
}

variable "video_retention_days" {
  description = "Delete videos after this many days (0 keeps them)."
  type        = number
  default     = 0
}

variable "web_cpu" {
  type    = number
  default = 256
}

variable "web_memory" {
  type    = number
  default = 512
}

variable "log_retention_days" {
  type    = number
  default = 7
}

variable "runner_token" {
  description = "Shared token for the CARLA runner (runner/carla_runner.py) to claim jobs and upload results. Empty = runner endpoints answer 503. Pass with TF_VAR_runner_token; never commit it."
  type        = string
  default     = ""
  sensitive   = true
}
