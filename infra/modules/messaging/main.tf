# Step 14 messaging. Two independent flows:
#
# 14a  kb bucket --(S3 event notification, *.md)--> SQS kb-ingest --(3 failed receives)--> kb-ingest-dlq
#      Consumer: app/messaging/worker.py (idempotent; deletes a message only on success).
#
# 14b  app --put_events--> custom bus --rule (source = support.service)--> CloudWatch Logs (audit trail)
#                                   |                                  \-> SQS audit (a 2nd subscriber)
#                                   \-- archive (30 days) -> `aws events start-replay`
#
# Every resource policy names exactly one source (bucket / rule ARN + account): least privilege.

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  # SQS: SSE with our CMK when given, else SQS-managed SSE (never unencrypted).
  sqs_managed_sse = var.kms_key_arn == null ? true : null
  event_pattern   = jsonencode({ source = [var.event_source] })
}

# --- 14a: knowledge-base ingestion -------------------------------------------------------
resource "aws_sqs_queue" "kb_ingest_dlq" {
  name                              = "${var.name_prefix}-kb-ingest-dlq"
  message_retention_seconds         = 1209600 # 14 days (maximum): time for a human to look
  sqs_managed_sse_enabled           = local.sqs_managed_sse
  kms_master_key_id                 = var.kms_key_arn
  kms_data_key_reuse_period_seconds = var.kms_key_arn == null ? null : 3600
}

resource "aws_sqs_queue" "kb_ingest" {
  name                              = "${var.name_prefix}-kb-ingest"
  visibility_timeout_seconds        = var.visibility_timeout_s
  receive_wait_time_seconds         = 20     # long polling by default
  message_retention_seconds         = 345600 # 4 days
  sqs_managed_sse_enabled           = local.sqs_managed_sse
  kms_master_key_id                 = var.kms_key_arn
  kms_data_key_reuse_period_seconds = var.kms_key_arn == null ? null : 3600

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.kb_ingest_dlq.arn
    maxReceiveCount     = var.max_receive_count
  })
}

# Only kb-ingest may use the DLQ as its dead-letter queue (and be the redrive target).
resource "aws_sqs_queue_redrive_allow_policy" "kb_ingest_dlq" {
  queue_url = aws_sqs_queue.kb_ingest_dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.kb_ingest.arn]
  })
}

data "aws_iam_policy_document" "kb_ingest" {
  statement {
    sid       = "KbBucketEventsOnly"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.kb_ingest.arn]

    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [var.kb_bucket_arn]
    }
    condition { # bucket names are global: also pin the account (confused deputy)
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_sqs_queue_policy" "kb_ingest" {
  queue_url = aws_sqs_queue.kb_ingest.id
  policy    = data.aws_iam_policy_document.kb_ingest.json
}

# NOTE: a bucket has ONE notification configuration. This resource owns all of it: never
# add a second aws_s3_bucket_notification for the same bucket (they overwrite each other).
resource "aws_s3_bucket_notification" "kb" {
  bucket = var.kb_bucket_id

  queue {
    id            = "kb-ingest-markdown"
    queue_arn     = aws_sqs_queue.kb_ingest.arn
    events        = ["s3:ObjectCreated:*", "s3:ObjectRemoved:*"]
    filter_suffix = ".md"
  }

  # S3 sends a test event when the configuration is saved: the queue policy must exist first.
  depends_on = [aws_sqs_queue_policy.kb_ingest]
}

# --- 14b: audit events --------------------------------------------------------------------
resource "aws_cloudwatch_event_bus" "support" {
  name = "${var.name_prefix}-support"
}

resource "aws_cloudwatch_event_archive" "audit" {
  name             = "${var.name_prefix}-audit"
  event_source_arn = aws_cloudwatch_event_bus.support.arn
  event_pattern    = local.event_pattern
  retention_days   = var.archive_retention_days
  description      = "Audit events for replay (aws events start-replay)."
}

resource "aws_cloudwatch_event_rule" "audit" {
  name           = "${var.name_prefix}-audit"
  event_bus_name = aws_cloudwatch_event_bus.support.name
  event_pattern  = local.event_pattern
  description    = "Every support.service event -> audit log + audit queue."
}

# Target 1: the audit trail. /aws/events/ is the prefix EventBridge log targets conventionally use.
resource "aws_cloudwatch_log_group" "audit" {
  name              = "/aws/events/${var.name_prefix}/audit"
  retention_in_days = var.audit_log_retention_days
  kms_key_id        = var.kms_key_arn
}

data "aws_iam_policy_document" "audit_logs" {
  statement {
    sid       = "EventBridgeWritesAuditLog"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.audit.arn}:*"]

    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com", "delivery.logs.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.audit.arn]
    }
  }
}

resource "aws_cloudwatch_log_resource_policy" "audit" {
  policy_name     = "${var.name_prefix}-audit-events"
  policy_document = data.aws_iam_policy_document.audit_logs.json
}

resource "aws_cloudwatch_event_target" "audit_log" {
  rule           = aws_cloudwatch_event_rule.audit.name
  event_bus_name = aws_cloudwatch_event_bus.support.name
  target_id      = "audit-log"
  arn            = aws_cloudwatch_log_group.audit.arn

  depends_on = [aws_cloudwatch_log_resource_policy.audit]
}

# Target 2: a queue, standing in for any other subscriber (fan-out: neither knows the other).
resource "aws_sqs_queue" "audit" {
  name                              = "${var.name_prefix}-audit"
  message_retention_seconds         = 1209600
  sqs_managed_sse_enabled           = local.sqs_managed_sse
  kms_master_key_id                 = var.kms_key_arn
  kms_data_key_reuse_period_seconds = var.kms_key_arn == null ? null : 3600
}

data "aws_iam_policy_document" "audit_queue" {
  statement {
    sid       = "AuditRuleOnly"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.audit.arn]

    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.audit.arn]
    }
  }
}

resource "aws_sqs_queue_policy" "audit" {
  queue_url = aws_sqs_queue.audit.id
  policy    = data.aws_iam_policy_document.audit_queue.json
}

resource "aws_cloudwatch_event_target" "audit_queue" {
  rule           = aws_cloudwatch_event_rule.audit.name
  event_bus_name = aws_cloudwatch_event_bus.support.name
  target_id      = "audit-queue"
  arn            = aws_sqs_queue.audit.arn

  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 10
  }

  depends_on = [aws_sqs_queue_policy.audit]
}
