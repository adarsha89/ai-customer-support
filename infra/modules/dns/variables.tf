variable "zone_name" {
  description = "DNS zone name (e.g. example.com or localdev.test)."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.zone_name))
    error_message = "zone_name must be a valid lower-case DNS domain name (no trailing dot)."
  }
}

variable "create_zone" {
  description = "true to create a Route 53 hosted zone; false to look up an existing one."
  type        = bool
  default     = true
}

variable "cert_domains" {
  description = "Regional DNS-validated ACM certificate domain names to issue in the current region."
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for d in var.cert_domains : can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", d))
    ])
    error_message = "Every entry in cert_domains must be a valid lower-case FQDN."
  }
}

variable "wait_for_validation" {
  description = "Whether to block on aws_acm_certificate_validation (false can be useful on LocalStack if validation isn't polled)."
  type        = bool
  default     = true
}

variable "alias_records" {
  description = "Map of FQDN -> alias target { dns_name, zone_id, evaluate_target_health } for A + AAAA records."
  type = map(object({
    dns_name               = string
    zone_id                = string
    evaluate_target_health = optional(bool, false)
  }))
  default = {}
}

variable "a_records" {
  description = "Map of FQDN -> IPv4 address list for plain A records."
  type        = map(list(string))
  default     = {}
}
