# Real AWS. Same modules as envs/local, plus (step 15) network, registry and compute.
# Costs money once applied. Steps 13-14: S3 + SSM standard parameters + Secrets Manager
# (~USD 0.40/secret/month) + one KMS key (~USD 1/month) + SQS/EventBridge/Logs (cents at this
# volume). Step 15 bills BY THE HOUR: ALB (~USD 20/month), 3 Fargate tasks (~USD 30-45/month),
# public IPv4 addresses (~USD 3.65/month each: ALB x2 + 3 tasks), ECR storage, Container
# Insights. `terraform destroy` when you're not using it. Order of the first apply:
#   1. terraform apply -target=module.registry       (repository only, no image_tag yet)
#   2. docker buildx build --platform linux/arm64 -t <repo>:<sha> --push .
#   3. put the secret values (aws secretsmanager put-secret-value ...)
#   4. terraform apply -var image_tag=<sha>          (network, compute, everything else)

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project    = var.project
      env        = var.environment
      managed_by = "terraform"
    }
  }
}

# Step 16: CloudFront viewer certs and CLOUDFRONT-scoped WAFv2 ACLs must live in us-east-1.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = {
      project    = var.project
      env        = var.environment
      managed_by = "terraform"
    }
  }
}

locals {
  name_prefix = "${var.project}-${var.environment}"
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

# Customer-managed key for the app's data (buckets, queues, audit log): rotation on.
# Services that write encrypted data on our behalf need the key explicitly:
#   s3 -> SQS kb-ingest (event notifications), events -> SQS audit, logs -> audit log group.
data "aws_iam_policy_document" "data_key" {
  statement {
    sid       = "AccountAdministersTheKey" # IAM policies in this account decide who else may use it
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }
  statement {
    sid       = "S3AndEventBridgeSendToEncryptedQueues"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com", "events.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
  statement {
    sid       = "CloudWatchLogsEncryptsTheAuditLog"
    actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values = [
        "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/events/${local.name_prefix}/*",
        "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/ecs/${local.name_prefix}/*",     # step 15
        "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/vpc/${local.name_prefix}/*", # step 18
      ]
    }
  }
  statement {
    sid       = "CloudWatchAlarmsUseSnsKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com", "sns.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
  statement {
    sid       = "CloudFrontOACDecryptsReports"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_kms_key" "data" {
  description             = "${local.name_prefix} app data (S3, SQS, logs, ECR)"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.data_key.json
}

resource "aws_kms_alias" "data" {
  name          = "alias/${local.name_prefix}-data"
  target_key_id = aws_kms_key.data.key_id
}

module "storage" {
  source = "../../modules/storage"

  name_prefix           = local.name_prefix
  environment           = var.environment
  kms_key_arn           = aws_kms_key.data.arn
  enable_reports_bucket = var.domain_name != null
}

module "config" {
  source = "../../modules/config"

  name_prefix = local.name_prefix
  parameters = {
    "s3/kb-bucket"        = module.storage.kb_bucket_name
    "s3/index-bucket"     = module.storage.index_bucket_name
    "llm/provider"        = "openai" # no Ollama in AWS
    "llm/chat-model"      = var.chat_model
    "llm/embedding-model" = var.embedding_model
    "prompt/version"      = var.prompt_version
    "sqs/kb-ingest-queue" = module.messaging.kb_ingest_queue_url
    "events/audit-bus"    = module.messaging.audit_bus_name
  }
  runtime_parameters = ["index/current"]
  # api-tokens (step 15): the APP_API_TOKENS JSON, read by the api and the ui's demo login.
  secret_names                = ["openai-api-key", "langfuse-secret-key", "api-tokens"]
  secret_recovery_window_days = 7
  kms_key_arn                 = aws_kms_key.data.arn
}

module "messaging" {
  source = "../../modules/messaging"

  name_prefix   = local.name_prefix
  kb_bucket_id  = module.storage.kb_bucket_name
  kb_bucket_arn = module.storage.kb_bucket_arn
  kms_key_arn   = aws_kms_key.data.arn
}

# --- Step 15: network, registry, compute -----------------------------------------------------

module "network" {
  source = "../../modules/network"

  name_prefix                    = local.name_prefix
  alb_ingress_cidrs              = var.domain_name == null ? var.alb_ingress_cidrs : []
  allow_cloudfront_origin_facing = var.domain_name != null
  enable_vpc_flow_logs           = true
  flow_log_kms_key_arn           = aws_kms_key.data.arn
}

module "registry" {
  source = "../../modules/registry"

  name        = local.name_prefix
  kms_key_arn = aws_kms_key.data.arn
}

locals {
  secret_arns = module.config.secret_arns
  # One place for the app's cloud configuration (non-secret). Same names as .env.example.
  common_env = {
    APP_LLM_PROVIDER    = "openai" # Fargate has no GPU: no Ollama in the cloud
    APP_CHAT_MODEL      = var.chat_model
    APP_EMBEDDING_MODEL = var.embedding_model
    APP_TRACING_ENABLED = tostring(var.tracing_enabled)
  }
  app_environment = {
    api = merge(local.common_env, {
      APP_PROMPT_VERSION  = var.prompt_version
      APP_CHAT_TIMEOUT_S  = tostring(var.chat_timeout_s)
      APP_INDEX_SOURCE    = "s3" # the worker's snapshot, loaded at startup
      APP_INDEX_BUCKET    = module.storage.index_bucket_name
      APP_INDEX_PARAMETER = module.config.runtime_parameter_names["index/current"]
      APP_AUDIT_SINK      = "eventbridge"
      APP_AUDIT_BUS_NAME  = module.messaging.audit_bus_name
      APP_LOG_FORMAT      = "json"
    })
    ui = {
      UI_API_URL   = "http://api:8000" # Service Connect, inside the VPC
      UI_TIMEOUT_S = tostring(var.chat_timeout_s + 10)
    }
    worker = merge(local.common_env, {
      APP_KB_BUCKET           = module.storage.kb_bucket_name
      APP_KB_INGEST_QUEUE_URL = module.messaging.kb_ingest_queue_url
      APP_INDEX_BUCKET        = module.storage.index_bucket_name
      APP_INDEX_PARAMETER     = module.config.runtime_parameter_names["index/current"]
      APP_LOG_FORMAT          = "json"
    })
  }
  # Only secrets that WILL have a value: a secret without one stops the task from starting.
  langfuse_secret = var.tracing_enabled ? { LANGFUSE_SECRET_KEY = local.secret_arns["langfuse-secret-key"] } : {}
  app_secrets = {
    api = merge({
      OPENAI_API_KEY = local.secret_arns["openai-api-key"]
      APP_API_TOKENS = local.secret_arns["api-tokens"]
    }, local.langfuse_secret)
    ui = { APP_API_TOKENS = local.secret_arns["api-tokens"] } # demo login (stand-in for OIDC)
    worker = merge({
      OPENAI_API_KEY = local.secret_arns["openai-api-key"]
    }, local.langfuse_secret)
  }
}

# --- Step 16: DNS + ACM origin cert -----------------------------------------------------------
locals {
  edge_enabled    = var.domain_name != null && var.image_tag != null
  support_fqdn    = var.domain_name == null ? null : "support.${var.domain_name}"
  alb_origin_fqdn = var.domain_name == null ? null : "origin.${var.domain_name}"
}

module "dns" {
  source = "../../modules/dns"
  count  = var.domain_name == null ? 0 : 1

  zone_name    = var.domain_name
  create_zone  = var.create_hosted_zone
  cert_domains = [local.alb_origin_fqdn]
}

# Created only once an image exists (image_tag set): ECS can't start a task without one.
module "compute" {
  source = "../../modules/compute"
  count  = var.image_tag == null ? 0 : 1

  name_prefix             = local.name_prefix
  region                  = var.region
  vpc_id                  = module.network.vpc_id
  subnet_ids              = module.network.public_subnet_ids
  alb_security_group_id   = module.network.alb_security_group_id
  tasks_security_group_id = module.network.tasks_security_group_id
  image                   = "${module.registry.repository_url}:${var.image_tag}"
  cpu_architecture        = var.cpu_architecture
  environment             = local.app_environment
  secrets                 = local.app_secrets
  chat_timeout_s          = var.chat_timeout_s

  enable_https            = var.domain_name != null
  alb_certificate_arn     = var.domain_name == null ? null : module.dns[0].certificate_arns[local.alb_origin_fqdn]
  origin_verify_secret    = var.origin_verify_secret
  blue_green_enabled      = var.blue_green_enabled
  blue_green_bake_minutes = var.blue_green_bake_minutes

  kms_key_arn         = aws_kms_key.data.arn
  kb_bucket_arn       = module.storage.kb_bucket_arn
  index_bucket_arn    = module.storage.index_bucket_arn
  kb_ingest_queue_arn = module.messaging.kb_ingest_queue_arn
  audit_bus_arn       = module.messaging.audit_bus_arn
  index_parameter_arn = module.config.runtime_parameter_arns["index/current"]
}

module "edge" {
  source = "../../modules/edge"
  count  = local.edge_enabled ? 1 : 0

  providers = {
    aws = aws.us_east_1
  }

  name_prefix                         = local.name_prefix
  domain_name                         = local.support_fqdn
  zone_id                             = module.dns[0].zone_id
  origin_domain_name                  = local.alb_origin_fqdn
  origin_verify_secret                = var.origin_verify_secret
  origin_read_timeout_s               = min(var.chat_timeout_s, 60)
  reports_bucket_arn                  = module.storage.reports_bucket_arn
  reports_bucket_regional_domain_name = module.storage.reports_bucket_regional_domain_name
  enable_waf                          = var.enable_waf
}

resource "aws_s3_bucket_policy" "reports" {
  count = local.edge_enabled ? 1 : 0

  bucket = module.storage.reports_bucket_name
  policy = module.edge[0].reports_bucket_policy_json
}

resource "aws_route53_record" "origin_a" {
  count = local.edge_enabled ? 1 : 0

  zone_id = module.dns[0].zone_id
  name    = local.alb_origin_fqdn
  type    = "A"

  alias {
    name                   = module.compute[0].alb_dns_name
    zone_id                = module.compute[0].alb_zone_id
    evaluate_target_health = true
  }
}

resource "aws_route53_record" "support_a" {
  count = local.edge_enabled ? 1 : 0

  zone_id = module.dns[0].zone_id
  name    = local.support_fqdn
  type    = "A"

  alias {
    name                   = module.edge[0].distribution_domain_name
    zone_id                = module.edge[0].distribution_hosted_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "support_aaaa" {
  count = local.edge_enabled ? 1 : 0

  zone_id = module.dns[0].zone_id
  name    = local.support_fqdn
  type    = "AAAA"

  alias {
    name                   = module.edge[0].distribution_domain_name
    zone_id                = module.edge[0].distribution_hosted_zone_id
    evaluate_target_health = false
  }
}

# Cost guard rail BEFORE the first hourly resource (step 18 adds alarms and a dashboard).
# Email at 80% of the forecast and 100% of the actual monthly spend. Budgets: first two free.
resource "aws_budgets_budget" "monthly" {
  count = var.budget_alert_email == null ? 0 : 1

  name         = "${local.name_prefix}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}

# --- Step 18: CloudWatch alarms + dashboard ---------------------------------------------------
module "observability" {
  source = "../../modules/observability"

  name_prefix               = local.name_prefix
  region                    = var.region
  kms_key_arn               = aws_kms_key.data.arn
  alarm_email               = var.budget_alert_email
  ingest_queue_name         = module.messaging.kb_ingest_queue_name
  dlq_name                  = module.messaging.kb_ingest_dlq_name
  enable_compute_alarms     = var.image_tag != null
  alb_arn_suffix            = one(module.compute[*].alb_arn_suffix)
  target_group_arn_suffixes = length(module.compute) == 1 ? module.compute[0].target_group_arn_suffixes : {}
  ecs_cluster_name          = one(module.compute[*].cluster_name)
}
