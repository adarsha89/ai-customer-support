variable "project" {
  type    = string
  default = "ai-support"
}

variable "region" {
  type    = string
  default = "eu-central-1"
}

variable "github_repo" {
  description = "Step 17: GitHub owner/repo (e.g. octocat/ai-customer-support) allowed via OIDC. null = no OIDC roles yet."
  type        = string
  default     = null

  validation {
    condition     = var.github_repo == null || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repo))
    error_message = "github_repo must be <owner>/<repo>."
  }
}

variable "deploy_environment" {
  description = "GitHub Environment name pinned in the OIDC deploy role trust policy."
  type        = string
  default     = "production"
}
