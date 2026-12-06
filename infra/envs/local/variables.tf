variable "project" {
  description = "Short project name used in resource names and tags."
  type        = string
  default     = "ai-support"
}

variable "region" {
  description = "AWS region (LocalStack accepts any; lstk defaults to us-east-1)."
  type        = string
  default     = "us-east-1"
}

variable "llm_provider" {
  type    = string
  default = "ollama"

  validation {
    condition     = contains(["ollama", "openai"], var.llm_provider)
    error_message = "llm_provider must be ollama or openai (same as APP_LLM_PROVIDER)."
  }
}

variable "chat_model" {
  type    = string
  default = "qwen2.5:14b-instruct"
}

variable "embedding_model" {
  type    = string
  default = "nomic-embed-text"
}

variable "prompt_version" {
  type    = string
  default = "v1"

  validation {
    condition     = can(regex("^v[0-9]+$", var.prompt_version))
    error_message = "prompt_version looks like v1, v2, ..."
  }
}

variable "chat_rate_limit" {
  type    = string
  default = "20/minute"
}
