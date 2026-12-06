variable "name_prefix" {
  description = "Path prefix for parameters and secrets, e.g. \"ai-support-local\"."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-40 chars of a-z, 0-9 and '-', not starting/ending with '-'."
  }
}

variable "parameters" {
  description = <<-EOT
    NON-secret settings stored as SSM String parameters under /<name_prefix>/<key>.
    Keys: lower-case path segments ("llm/chat-model"). Secret values never go here:
    everything in Terraform ends up in plain text in the state file.
  EOT
  type        = map(string)
  default     = {}

  validation {
    condition = alltrue([
      for k in keys(var.parameters) : can(regex("^[a-z0-9][a-z0-9/_-]{0,100}[a-z0-9]$", k))
    ])
    error_message = "Parameter keys must be lower-case path segments (a-z, 0-9, '/', '_', '-')."
  }

  # Guard rail for rule "no secret values in Terraform": a key that names a secret is
  # rejected; secrets go to var.secret_names and get their value out of band.
  validation {
    condition = alltrue([
      for k in keys(var.parameters) : !can(regex("(secret|password|token|api[-_]?key|private)", k))
    ])
    error_message = "Parameter keys must not name secrets (secret/password/token/api-key): use secret_names."
  }
}

variable "secret_names" {
  description = "Secrets Manager secrets to create EMPTY (no value). Set values with `aws secretsmanager put-secret-value`."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for s in var.secret_names : can(regex("^[a-z0-9][a-z0-9_-]{0,62}$", s))])
    error_message = "Secret names must be lower-case: a-z, 0-9, '_' and '-'."
  }
}

variable "secret_recovery_window_days" {
  description = "0 = delete immediately on destroy (local only); 7-30 elsewhere."
  type        = number
  default     = 30

  validation {
    condition     = var.secret_recovery_window_days == 0 || (var.secret_recovery_window_days >= 7 && var.secret_recovery_window_days <= 30)
    error_message = "secret_recovery_window_days must be 0 or between 7 and 30."
  }
}

variable "runtime_parameters" {
  description = "Keys of parameters the application writes (Terraform only creates them)."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for k in var.runtime_parameters : can(regex("^[a-z0-9][a-z0-9/_-]{0,100}[a-z0-9]$", k))])
    error_message = "Runtime parameter keys must be lower-case path segments (a-z, 0-9, '/', '_', '-')."
  }
}

variable "runtime_parameter_initial_value" {
  description = "Placeholder until the app writes a value (app/messaging/index_snapshot.py NO_SNAPSHOT)."
  type        = string
  default     = "none"
}

variable "kms_key_arn" {
  description = "Optional CMK encrypting Secrets Manager secrets (null = AWS-managed key)."
  type        = string
  default     = null
}
