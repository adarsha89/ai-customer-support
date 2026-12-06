variable "name_prefix" {
  description = "Prefix for every name, e.g. \"ai-support-dev\"."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-32 chars of a-z, 0-9 and '-'."
  }
}

variable "cidr_block" {
  description = "VPC address range. Each public subnet gets a /20 of it."
  type        = string
  default     = "10.20.0.0/16"

  validation {
    condition     = can(cidrhost(var.cidr_block, 0)) && tonumber(split("/", var.cidr_block)[1]) <= 16
    error_message = "cidr_block must be a valid IPv4 CIDR of /16 or larger."
  }
}

variable "az_count" {
  description = "Availability zones (an ALB needs subnets in at least 2)."
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 3
    error_message = "az_count must be 2 or 3 (an ALB needs at least 2 AZs)."
  }
}

variable "alb_ingress_cidrs" {
  description = "Who may reach the ALB on port 80. Step 16 replaces this with the CloudFront prefix list."
  type        = list(string)
  default     = ["0.0.0.0/0"]

  validation {
    condition     = alltrue([for c in var.alb_ingress_cidrs : can(cidrhost(c, 0))])
    error_message = "alb_ingress_cidrs must be IPv4 CIDRs."
  }
}

variable "app_ports" {
  description = "Container ports the ALB forwards to (api 8000, ui 8501)."
  type        = list(number)
  default     = [8000, 8501]
}

variable "internal_ports" {
  description = "Ports tasks may call on each other (Service Connect: ui -> api:8000)."
  type        = list(number)
  default     = [8000]
}

variable "allow_cloudfront_origin_facing" {
  description = "Step 16: allow TCP 443 to the ALB only from com.amazonaws.global.cloudfront.origin-facing."
  type        = bool
  default     = false
}

variable "enable_vpc_flow_logs" {
  description = "Step 18: ship rejected VPC traffic logs to CloudWatch Logs (closes Trivy AWS-0178)."
  type        = bool
  default     = false
}

variable "flow_log_retention_days" {
  type    = number
  default = 14
}

variable "flow_log_kms_key_arn" {
  type    = string
  default = null
}
