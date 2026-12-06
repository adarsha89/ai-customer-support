variable "name_prefix" {
  description = "Prefix for every name, e.g. \"ai-support-local\"."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-32 chars of a-z, 0-9 and '-' (EventBridge archive names are max 48)."
  }
}

variable "kb_bucket_id" {
  description = "Knowledge-base bucket name (storage module): its .md changes are sent to the kb-ingest queue."
  type        = string
}

variable "kb_bucket_arn" {
  description = "ARN of that bucket: the only source allowed to send to the kb-ingest queue."
  type        = string

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:s3:::[a-z0-9.-]+$", var.kb_bucket_arn))
    error_message = "kb_bucket_arn must be an S3 bucket ARN."
  }
}

variable "kms_key_arn" {
  description = <<-EOT
    Customer-managed KMS key for the queues and the audit log group. null = SQS-managed SSE
    (LocalStack). The key policy must allow s3, events and logs to use it (see envs/aws).
  EOT
  type        = string
  default     = null

  validation {
    condition     = var.kms_key_arn == null || can(regex("^arn:aws[a-z-]*:kms:", var.kms_key_arn))
    error_message = "kms_key_arn must be a KMS key ARN or null."
  }
}

variable "visibility_timeout_s" {
  description = <<-EOT
    How long a received message stays hidden. Must be longer than the worst-case ingest
    (sync bucket + embed + snapshot); otherwise a second worker gets the same message
    while the first is still working.
  EOT
  type        = number
  default     = 300

  validation {
    condition     = var.visibility_timeout_s >= 60 && var.visibility_timeout_s <= 43200
    error_message = "visibility_timeout_s must be 60-43200 (12 h, the SQS maximum)."
  }
}

variable "max_receive_count" {
  description = "Receives before SQS moves a message to the DLQ (poison message protection)."
  type        = number
  default     = 3

  validation {
    condition     = var.max_receive_count >= 1 && var.max_receive_count <= 10
    error_message = "max_receive_count must be 1-10."
  }
}

variable "event_source" {
  description = "EventBridge `source` the app publishes with (app/messaging/events.py SOURCE)."
  type        = string
  default     = "support.service"
}

variable "archive_retention_days" {
  description = "How long the bus archive keeps events for replay. 0 = forever (don't)."
  type        = number
  default     = 30

  validation {
    condition     = var.archive_retention_days >= 1 && var.archive_retention_days <= 365
    error_message = "archive_retention_days must be 1-365."
  }
}

variable "audit_log_retention_days" {
  description = "CloudWatch Logs retention for the audit trail (one of the values CloudWatch allows)."
  type        = number
  default     = 30

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.audit_log_retention_days)
    error_message = "audit_log_retention_days must be a CloudWatch Logs retention value (1, 3, 5, 7, 14, 30, ... 3653)."
  }
}
