# Data sources are mocked too: give the policy documents valid JSON (resources validate it)
# and the account a fixed id. Assertions read the documents' statement INPUTS instead.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "111122223333"
    }
  }
}

# Distinct, valid ARNs per resource (the provider validates ARNs; a shared mock value
# would make every "x.arn == y.arn" assertion pass by accident).
override_resource {
  target = aws_sqs_queue.kb_ingest
  values = {
    arn = "arn:aws:sqs:eu-central-1:111122223333:ai-support-test-kb-ingest"
    url = "https://sqs.eu-central-1.amazonaws.com/111122223333/ai-support-test-kb-ingest"
  }
}

override_resource {
  target = aws_sqs_queue.kb_ingest_dlq
  values = {
    arn = "arn:aws:sqs:eu-central-1:111122223333:ai-support-test-kb-ingest-dlq"
    url = "https://sqs.eu-central-1.amazonaws.com/111122223333/ai-support-test-kb-ingest-dlq"
  }
}

override_resource {
  target = aws_sqs_queue.audit
  values = {
    arn = "arn:aws:sqs:eu-central-1:111122223333:ai-support-test-audit"
    url = "https://sqs.eu-central-1.amazonaws.com/111122223333/ai-support-test-audit"
  }
}

override_resource {
  target = aws_cloudwatch_event_bus.support
  values = {
    arn = "arn:aws:events:eu-central-1:111122223333:event-bus/ai-support-test-support"
  }
}

override_resource {
  target = aws_cloudwatch_event_rule.audit
  values = {
    arn = "arn:aws:events:eu-central-1:111122223333:rule/ai-support-test-support/ai-support-test-audit"
  }
}

override_resource {
  target = aws_cloudwatch_log_group.audit
  values = {
    arn = "arn:aws:logs:eu-central-1:111122223333:log-group:/aws/events/ai-support-test/audit"
  }
}

variables {
  name_prefix   = "ai-support-test"
  kb_bucket_id  = "ai-support-test-kb"
  kb_bucket_arn = "arn:aws:s3:::ai-support-test-kb"
}

run "kb_ingest_redrives_to_the_dlq_after_three_receives" {
  command = apply

  assert {
    condition     = jsondecode(aws_sqs_queue.kb_ingest.redrive_policy).maxReceiveCount == 3
    error_message = "A poison message must reach the DLQ after 3 receives."
  }
  assert {
    condition     = jsondecode(aws_sqs_queue.kb_ingest.redrive_policy).deadLetterTargetArn == aws_sqs_queue.kb_ingest_dlq.arn
    error_message = "kb-ingest must dead-letter into kb-ingest-dlq."
  }
  assert {
    condition     = jsondecode(aws_sqs_queue_redrive_allow_policy.kb_ingest_dlq.redrive_allow_policy).sourceQueueArns == [aws_sqs_queue.kb_ingest.arn]
    error_message = "Only kb-ingest may use the DLQ."
  }
  assert {
    condition     = aws_sqs_queue.kb_ingest_dlq.message_retention_seconds == 1209600
    error_message = "The DLQ keeps messages 14 days (time for a human)."
  }
}

run "kb_ingest_timing" {
  command = plan

  assert {
    condition     = aws_sqs_queue.kb_ingest.visibility_timeout_seconds == 300
    error_message = "Default visibility timeout must cover a full ingest."
  }
  assert {
    condition     = aws_sqs_queue.kb_ingest.receive_wait_time_seconds == 20
    error_message = "Long polling (20 s) by default."
  }
}

run "only_the_kb_bucket_may_send_to_kb_ingest" {
  command = apply

  assert {
    condition = anytrue([
      for c in data.aws_iam_policy_document.kb_ingest.statement[0].condition :
      c.variable == "aws:SourceArn" && c.values == tolist(["arn:aws:s3:::ai-support-test-kb"])
    ])
    error_message = "The queue policy must name the kb bucket as the only source."
  }
  assert {
    condition = anytrue([
      for c in data.aws_iam_policy_document.kb_ingest.statement[0].condition : c.variable == "aws:SourceAccount"
    ])
    error_message = "The queue policy must pin the account (confused deputy)."
  }
  assert {
    condition     = data.aws_iam_policy_document.kb_ingest.statement[0].actions == toset(["sqs:SendMessage"])
    error_message = "S3 only needs sqs:SendMessage."
  }
}

run "markdown_changes_are_notified" {
  command = apply

  assert {
    condition     = one(aws_s3_bucket_notification.kb.queue).filter_suffix == ".md"
    error_message = "Only .md objects trigger ingestion."
  }
  assert {
    condition     = one(aws_s3_bucket_notification.kb.queue).events == toset(["s3:ObjectCreated:*", "s3:ObjectRemoved:*"])
    error_message = "Creates AND deletes must reach the worker (deletes remove chunks)."
  }
  assert {
    condition     = one(aws_s3_bucket_notification.kb.queue).queue_arn == aws_sqs_queue.kb_ingest.arn
    error_message = "Notifications go to kb-ingest."
  }
}

run "audit_bus_rule_archive_and_targets" {
  command = apply

  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.audit.event_pattern).source == ["support.service"]
    error_message = "The rule must match the app's event source."
  }
  assert {
    condition     = aws_cloudwatch_event_archive.audit.retention_days == 30
    error_message = "The archive keeps 30 days for replay."
  }
  assert {
    condition     = aws_cloudwatch_event_archive.audit.event_source_arn == aws_cloudwatch_event_bus.support.arn
    error_message = "The archive records the custom bus."
  }
  assert {
    condition     = aws_cloudwatch_event_target.audit_log.arn == aws_cloudwatch_log_group.audit.arn && aws_cloudwatch_event_target.audit_queue.arn == aws_sqs_queue.audit.arn
    error_message = "Fan-out: one rule, two targets (log group + queue)."
  }
  assert {
    condition     = aws_cloudwatch_log_group.audit.retention_in_days == 30
    error_message = "Audit log retention must be set (never 'forever' by accident)."
  }
  assert {
    condition = anytrue([
      for c in data.aws_iam_policy_document.audit_queue.statement[0].condition :
      c.variable == "aws:SourceArn" && c.values == tolist([aws_cloudwatch_event_rule.audit.arn])
    ])
    error_message = "Only the audit rule may send to the audit queue."
  }
}

run "customer_managed_key_is_used_when_given" {
  command = plan
  variables {
    kms_key_arn = "arn:aws:kms:eu-central-1:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab"
  }

  assert {
    condition = alltrue([
      for q in [aws_sqs_queue.kb_ingest, aws_sqs_queue.kb_ingest_dlq, aws_sqs_queue.audit] :
      q.kms_master_key_id == var.kms_key_arn
    ])
    error_message = "Every queue must use the CMK when one is given."
  }
  assert {
    condition     = aws_cloudwatch_log_group.audit.kms_key_id == var.kms_key_arn
    error_message = "The audit log group must use the CMK when one is given."
  }
}

run "sqs_managed_encryption_without_a_key" {
  command = plan

  assert {
    condition = alltrue([
      for q in [aws_sqs_queue.kb_ingest, aws_sqs_queue.kb_ingest_dlq, aws_sqs_queue.audit] :
      q.sqs_managed_sse_enabled == true
    ])
    error_message = "Queues are never unencrypted."
  }
}

run "rejects_a_short_visibility_timeout" {
  command = plan
  variables {
    visibility_timeout_s = 30
  }
  expect_failures = [var.visibility_timeout_s]
}

run "rejects_max_receive_count_zero" {
  command = plan
  variables {
    max_receive_count = 0
  }
  expect_failures = [var.max_receive_count]
}

run "rejects_a_non_bucket_arn" {
  command = plan
  variables {
    kb_bucket_arn = "arn:aws:sqs:eu-central-1:111122223333:queue"
  }
  expect_failures = [var.kb_bucket_arn]
}

run "rejects_an_unsupported_log_retention" {
  command = plan
  variables {
    audit_log_retention_days = 10
  }
  expect_failures = [var.audit_log_retention_days]
}
