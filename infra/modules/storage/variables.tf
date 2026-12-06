variable "name_prefix" {
  description = "Prefix for every bucket name, e.g. \"ai-support-local\". Lower-case, DNS-safe."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-40 chars of a-z, 0-9 and '-', not starting/ending with '-'."
  }
}

variable "environment" {
  description = "Environment name; ends up in tags and names."
  type        = string

  validation {
    condition     = contains(["local", "dev", "prod"], var.environment)
    error_message = "environment must be one of: local, dev, prod."
  }
}

variable "force_destroy" {
  description = "Allow destroying non-empty buckets. true only where data is disposable (local)."
  type        = bool
  default     = false
}

variable "noncurrent_version_days" {
  description = "Days to keep old object versions (rollback window for knowledge-base edits)."
  type        = number
  default     = 30

  validation {
    condition     = var.noncurrent_version_days >= 1 && var.noncurrent_version_days <= 365
    error_message = "noncurrent_version_days must be between 1 and 365."
  }
}

variable "kms_key_arn" {
  description = "Customer-managed KMS key for SSE-KMS. null = SSE-S3 (AES256), fine for local."
  type        = string
  default     = null

  validation {
    condition     = var.kms_key_arn == null || can(regex("^arn:aws[a-z-]*:kms:", var.kms_key_arn))
    error_message = "kms_key_arn must be a KMS key ARN (arn:aws:kms:...) or null."
  }
}

variable "enable_reports_bucket" {
  description = "Create a private reports bucket for CloudFront OAC static site hosting (step 16)."
  type        = bool
  default     = false
}
