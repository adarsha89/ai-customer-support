variable "name_prefix" {
  description = "Prefix for every name, e.g. \"ai-support-dev\"."
  type        = string

  validation {
    # ALB and target group names are max 32 chars; "-api" / "-ui" are added.
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,26}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-28 chars of a-z, 0-9 and '-' (ALB/target group names are max 32)."
  }
}

variable "region" {
  type = string
}

# --- network (modules/network) -------------------------------------------------------------
variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Public subnets in >= 2 AZs, for the ALB and the tasks."
  type        = list(string)

  validation {
    condition     = length(var.subnet_ids) >= 2
    error_message = "An ALB needs subnets in at least 2 AZs."
  }
}

variable "alb_security_group_id" {
  type = string
}

variable "tasks_security_group_id" {
  type = string
}

# --- image -----------------------------------------------------------------------------------
variable "image" {
  description = "Full image reference: <ecr repository url>:<immutable tag> (the git SHA). Never :latest."
  type        = string

  validation {
    condition     = can(regex("^[^:]+:[A-Za-z0-9_.-]{1,128}$", var.image)) && !endswith(var.image, ":latest")
    error_message = "image must be <repository>:<tag> with an explicit tag other than latest."
  }
}

variable "cpu_architecture" {
  description = "ARM64 (Graviton: ~20% cheaper per vCPU-hour, native on Apple silicon) or X86_64. Must match the image."
  type        = string
  default     = "ARM64"

  validation {
    condition     = contains(["ARM64", "X86_64"], var.cpu_architecture)
    error_message = "cpu_architecture must be ARM64 or X86_64."
  }
}

variable "sizes" {
  description = "Fargate CPU units / memory MiB per service (only valid Fargate combinations)."
  type = map(object({
    cpu    = number
    memory = number
  }))
  default = {
    api    = { cpu = 512, memory = 2048 } # chromadb + LangGraph + the MCP subprocess
    ui     = { cpu = 256, memory = 512 }
    worker = { cpu = 512, memory = 1024 } # embeds and snapshots the knowledge base
  }

  validation {
    condition     = toset(keys(var.sizes)) == toset(["api", "ui", "worker"])
    error_message = "sizes needs exactly the keys api, ui and worker."
  }
}

variable "desired_count" {
  description = <<-EOT
    Tasks per service. Keep 1 until state is shared: the conversation checkpointer (SQLite
    file), the repository (in memory) and the rate limiter (in memory) live inside one task.
  EOT
  type        = number
  default     = 1

  validation {
    condition     = var.desired_count >= 0 && var.desired_count <= 1
    error_message = "desired_count must be 0 or 1 until conversation state, repository and rate limiter are shared (see guidance step 15)."
  }
}

# --- configuration ---------------------------------------------------------------------------
variable "environment" {
  description = "Plain (non-secret) env vars per service: { api = {...}, ui = {...}, worker = {...} }."
  type        = map(map(string))

  validation {
    condition     = toset(keys(var.environment)) == toset(["api", "ui", "worker"])
    error_message = "environment needs exactly the keys api, ui and worker."
  }

  # Guard rail: a secret in `environment` would be visible in the task definition (console,
  # API, Terraform state). Secrets go to var.secrets (Secrets Manager -> valueFrom).
  validation {
    condition = alltrue(flatten([
      for svc, env in var.environment : [
        for name in keys(env) : !can(regex("(SECRET|PASSWORD|TOKEN|API_KEY|PRIVATE)", upper(name)))
      ]
    ]))
    error_message = "environment must not contain secrets (names with SECRET/PASSWORD/TOKEN/API_KEY): use secrets."
  }
}

variable "secrets" {
  description = "Secrets per service: env var name -> Secrets Manager secret ARN (injected at start)."
  type        = map(map(string))

  validation {
    condition     = toset(keys(var.secrets)) == toset(["api", "ui", "worker"])
    error_message = "secrets needs exactly the keys api, ui and worker."
  }

  validation {
    condition = alltrue(flatten([
      for svc, s in var.secrets : [for arn in values(s) : can(regex("^arn:aws[a-z-]*:secretsmanager:", arn))]
    ]))
    error_message = "Every secret must be a Secrets Manager ARN."
  }
}

# --- what the app may call (task roles) ------------------------------------------------------
variable "kms_key_arn" {
  description = "The app data key (buckets, queues, logs). The task roles may use it for those only."
  type        = string
}

variable "kb_bucket_arn" {
  type = string
}

variable "index_bucket_arn" {
  type = string
}

variable "kb_ingest_queue_arn" {
  type = string
}

variable "audit_bus_arn" {
  type = string
}

variable "index_parameter_arn" {
  description = "SSM parameter index/current: the api reads it, the worker writes it."
  type        = string
}

# --- operations ------------------------------------------------------------------------------
variable "log_retention_days" {
  type    = number
  default = 30

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365], var.log_retention_days)
    error_message = "log_retention_days must be a CloudWatch Logs retention value (1, 3, 5, 7, 14, 30, ... 365)."
  }
}

variable "container_insights" {
  description = "enhanced | enabled | disabled. Container Insights metrics are billed as custom metrics."
  type        = string
  default     = "enabled"

  validation {
    condition     = contains(["enhanced", "enabled", "disabled"], var.container_insights)
    error_message = "container_insights must be enhanced, enabled or disabled."
  }
}

variable "chat_timeout_s" {
  description = "The API's APP_CHAT_TIMEOUT_S. The ALB idle timeout and the Service Connect per-request timeout are set above it."
  type        = number
  default     = 120
}

variable "alb_deletion_protection" {
  type    = bool
  default = false
}

# --- Step 16: edge TLS + origin verification -------------------------------------------------
variable "enable_https" {
  description = "Plan-time switch enabling HTTPS :443 + X-Origin-Verify on the ALB (step 16)."
  type        = bool
  default     = false
}

variable "alb_certificate_arn" {
  description = "Regional ACM certificate ARN for the ALB HTTPS listener (null = HTTP only, step 15)."
  type        = string
  default     = null
}

variable "origin_verify_secret" {
  description = "Expected X-Origin-Verify header value from CloudFront when alb_certificate_arn is set."
  type        = string
  default     = null
  sensitive   = true
}

# --- Step 17: ECS native Blue/Green deployments ----------------------------------------------
variable "blue_green_enabled" {
  description = "Use ECS native BLUE_GREEN strategy for api and ui instead of ROLLING."
  type        = bool
  default     = false
}

variable "blue_green_bake_minutes" {
  description = "Minutes to keep the old (blue) task set alive before terminating after cutover."
  type        = number
  default     = 5

  validation {
    condition     = var.blue_green_bake_minutes >= 0 && var.blue_green_bake_minutes <= 1440
    error_message = "blue_green_bake_minutes must be between 0 and 1440."
  }
}
