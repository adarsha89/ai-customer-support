variable "name_prefix" {
  description = "Prefix for resource names, e.g. \"ai-support-dev\"."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-32 chars of a-z, 0-9 and '-'."
  }
}

variable "domain_name" {
  description = "Public viewer domain served by CloudFront, e.g. support.example.com."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.domain_name))
    error_message = "domain_name must be a valid lower-case FQDN."
  }
}

variable "zone_id" {
  description = "Route 53 hosted zone ID used for us-east-1 ACM DNS validation."
  type        = string
}

variable "origin_domain_name" {
  description = "HTTPS origin hostname pointing to the ALB (e.g. origin.example.com)."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.origin_domain_name))
    error_message = "origin_domain_name must be a valid lower-case FQDN."
  }
}

variable "origin_verify_secret" {
  description = "Shared secret sent as X-Origin-Verify from CloudFront to the ALB (pass via TF_VAR_origin_verify_secret)."
  type        = string
  sensitive   = true

  validation {
    condition     = length(var.origin_verify_secret) >= 16
    error_message = "origin_verify_secret must be at least 16 characters."
  }
}

variable "origin_read_timeout_s" {
  description = "CloudFront custom origin read timeout in seconds (1-60; default 60)."
  type        = number
  default     = 60

  validation {
    condition     = var.origin_read_timeout_s >= 1 && var.origin_read_timeout_s <= 60
    error_message = "CloudFront origin_read_timeout_s must be between 1 and 60 (service quota default)."
  }
}

variable "reports_bucket_arn" {
  type = string
}

variable "reports_bucket_regional_domain_name" {
  type = string
}

variable "enable_waf" {
  description = "Attach an AWS WAFv2 Web ACL (CLOUDFRONT scope in us-east-1; ~USD 5/mo + rules)."
  type        = bool
  default     = false
}

variable "waf_rate_limit" {
  description = "Max requests per 5-minute window per IP when enable_waf is true (WAF minimum is 100)."
  type        = number
  default     = 1000

  validation {
    condition     = var.waf_rate_limit >= 100
    error_message = "AWS WAFv2 rate_based_statement limit must be at least 100."
  }
}
