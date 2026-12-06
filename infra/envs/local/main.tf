# Local environment: LocalStack (Hobby plan: S3, SSM, Secrets Manager, SQS, EventBridge,
# CloudWatch Logs are free).
# Run through lstk, which writes localstack_providers_override.tf (git-ignored) pointing every
# AWS endpoint at http://localhost:4566 with test credentials:
#   lstk start && cd infra/envs/local && lstk tf init && lstk tf apply
# State is local (terraform.tfstate, git-ignored). Hobby has no persistence: after a LocalStack
# restart the state still lists resources that no longer exist -> `lstk tf apply` recreates them.

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project    = var.project
      env        = "local"
      managed_by = "terraform"
    }
  }
}

locals {
  name_prefix = "${var.project}-local"
}

module "storage" {
  source = "../../modules/storage"

  name_prefix   = local.name_prefix
  environment   = "local"
  force_destroy = true # disposable data
}

module "config" {
  source = "../../modules/config"

  name_prefix = local.name_prefix
  parameters = {
    "s3/kb-bucket"        = module.storage.kb_bucket_name
    "s3/index-bucket"     = module.storage.index_bucket_name
    "llm/provider"        = var.llm_provider
    "llm/chat-model"      = var.chat_model
    "llm/embedding-model" = var.embedding_model
    "prompt/version"      = var.prompt_version
    "rate-limit/chat"     = var.chat_rate_limit
    "sqs/kb-ingest-queue" = module.messaging.kb_ingest_queue_url
    "events/audit-bus"    = module.messaging.audit_bus_name
  }
  runtime_parameters          = ["index/current"] # written by the worker (step 14)
  secret_names                = ["openai-api-key", "langfuse-secret-key"]
  secret_recovery_window_days = 0 # recreate freely after destroy
}

module "messaging" {
  source = "../../modules/messaging"

  name_prefix   = local.name_prefix
  kb_bucket_id  = module.storage.kb_bucket_name
  kb_bucket_arn = module.storage.kb_bucket_arn
  # LocalStack: SQS-managed encryption (no CMK), the module's defaults otherwise
  # (visibility 300 s, 3 receives -> DLQ, 30-day archive and audit log).
}

# Step 16 (LocalStack Hobby): Route 53 zone + ACM cert (CloudFront and WAF are AWS-only).
module "dns" {
  source = "../../modules/dns"

  zone_name           = "localdev.test"
  cert_domains        = ["support.localdev.test"]
  wait_for_validation = false
  a_records = {
    "support.localdev.test" = ["127.0.0.1"]
  }
}
