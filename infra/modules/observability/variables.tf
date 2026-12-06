variable "name_prefix" {
  type = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-32 chars of a-z, 0-9 and '-'."
  }
}

variable "region" {
  type = string
}

variable "kms_key_arn" {
  description = "KMS key encrypting the SNS alarm topic."
  type        = string
}

variable "alarm_email" {
  description = "Email address subscribed to CloudWatch alarm notifications (optional)."
  type        = string
  default     = null
}

variable "metrics_namespace" {
  description = "CloudWatch EMF namespace matching APP_METRICS_NAMESPACE."
  type        = string
  default     = "AICustomerSupport"
}

variable "llm_error_threshold" {
  type    = number
  default = 3

  validation {
    condition     = var.llm_error_threshold >= 1
    error_message = "llm_error_threshold must be >= 1."
  }
}

variable "ingest_queue_name" {
  type = string
}

variable "dlq_name" {
  type = string
}

variable "alb_arn_suffix" {
  type    = string
  default = null
}

variable "target_group_arn_suffixes" {
  type    = map(string)
  default = {}
}

variable "ecs_cluster_name" {
  type    = string
  default = null
}

variable "ecs_service_names" {
  type    = set(string)
  default = ["api", "ui", "worker"]
}

variable "desired_task_count" {
  type    = number
  default = 1
}

variable "enable_compute_alarms" {
  description = "True when compute is deployed (plan-time known switch for ALB and ECS alarms)."
  type        = bool
  default     = false
}

variable "target_group_keys" {
  type    = set(string)
  default = ["api", "ui"]
}
