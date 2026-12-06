variable "project" {
  type    = string
  default = "ai-support"
}

variable "environment" {
  type    = string
  default = "dev"

  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment must be dev or prod."
  }
}

variable "region" {
  type    = string
  default = "eu-central-1"
}

variable "chat_model" {
  type    = string
  default = "gpt-5-mini"
}

variable "embedding_model" {
  type    = string
  default = "text-embedding-3-small"
}

variable "prompt_version" {
  type    = string
  default = "v1"

  validation {
    condition     = can(regex("^v[0-9]+$", var.prompt_version))
    error_message = "prompt_version looks like v1, v2, ..."
  }
}

# --- Step 15 -----------------------------------------------------------------------------------
variable "image_tag" {
  description = "Immutable image tag in ECR (the git SHA). null = no compute yet (first apply: registry only)."
  type        = string
  default     = null

  validation {
    condition     = var.image_tag == null || (can(regex("^[A-Za-z0-9_.-]{1,128}$", var.image_tag)) && var.image_tag != "latest")
    error_message = "image_tag must be an explicit tag (e.g. the git SHA), never latest."
  }
}

variable "cpu_architecture" {
  description = "ARM64 (Graviton, cheaper; build with --platform linux/arm64) or X86_64."
  type        = string
  default     = "ARM64"
}

variable "chat_timeout_s" {
  description = "APP_CHAT_TIMEOUT_S. Proxy timeouts (ALB, Service Connect) are set above it."
  type        = number
  default     = 120
}

variable "tracing_enabled" {
  description = "Langfuse tracing. true needs a value in the langfuse-secret-key secret first."
  type        = bool
  default     = false
}

variable "alb_ingress_cidrs" {
  description = "Who may reach the ALB (HTTP until step 16). Narrow it to your own IP while testing."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "budget_alert_email" {
  description = "Where budget alerts go. null = no budget (not recommended before applying step 15)."
  type        = string
  default     = null
}

variable "monthly_budget_usd" {
  type    = number
  default = 100
}

# --- Step 16: Edge (Route 53, ACM, CloudFront, optional WAF) ---------------------------------
variable "domain_name" {
  description = "Base domain name (creates support.<domain> via CloudFront and origin.<domain> for the ALB). null = step 15 ALB-only."
  type        = string
  default     = null
}

variable "create_hosted_zone" {
  description = "true to create the Route 53 hosted zone; false if the registrar/account already owns it."
  type        = bool
  default     = true
}

variable "origin_verify_secret" {
  description = "Shared secret for X-Origin-Verify between CloudFront and the ALB (set via TF_VAR_origin_verify_secret)."
  type        = string
  default     = null
  sensitive   = true
}

variable "enable_waf" {
  description = "Attach AWS WAFv2 to CloudFront (adds ~USD 5/mo + rules)."
  type        = bool
  default     = false
}

# --- Step 17: ECS native Blue/Green ----------------------------------------------------------
variable "blue_green_enabled" {
  description = "Enable ECS native BLUE_GREEN deployments for api and ui."
  type        = bool
  default     = false
}

variable "blue_green_bake_minutes" {
  description = "Minutes to keep the old (blue) task set alive after cutover."
  type        = number
  default     = 5
}
