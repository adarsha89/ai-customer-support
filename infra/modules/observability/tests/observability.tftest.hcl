mock_provider "aws" {
  mock_resource "aws_sns_topic" {
    defaults = {
      arn = "arn:aws:sns:eu-central-1:111122223333:ai-support-test-alarms"
    }
  }
}

variables {
  name_prefix       = "ai-support-test"
  region            = "eu-central-1"
  kms_key_arn       = "arn:aws:kms:eu-central-1:111122223333:key/11111111-2222-3333-4444-555555555555"
  ingest_queue_name = "ai-support-test-kb-ingest"
  dlq_name          = "ai-support-test-kb-ingest-dlq"
  alarm_email       = "alerts@example.test"
}

run "creates_dlq_and_llm_alarms_encrypted_sns_and_valid_dashboard" {
  command = apply

  assert {
    condition     = aws_sns_topic.alarms.kms_master_key_id == var.kms_key_arn && length(aws_sns_topic_subscription.email) == 1
    error_message = "SNS alarm topic must be KMS-encrypted and subscribed to alarm_email."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.dlq_depth.threshold == 1 && aws_cloudwatch_metric_alarm.dlq_depth.dimensions["QueueName"] == "ai-support-test-kb-ingest-dlq"
    error_message = "DLQ alarm must fire at depth >= 1 on the kb-ingest DLQ."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.llm_errors.namespace == "AICustomerSupport" && aws_cloudwatch_metric_alarm.llm_errors.metric_name == "LlmErrors"
    error_message = "LLM error alarm must read the EMF LlmErrors metric."
  }
  assert {
    condition     = can(jsondecode(aws_cloudwatch_dashboard.this.dashboard_body))
    error_message = "Dashboard body must be valid JSON."
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.alb_5xx_rate) == 0 && length(aws_cloudwatch_metric_alarm.ecs_running_tasks) == 0
    error_message = "ALB/ECS alarms stay disabled until compute is created."
  }
}

run "enables_alb_and_ecs_alarms_when_compute_is_wired" {
  command = apply

  variables {
    enable_compute_alarms     = true
    alb_arn_suffix            = "app/ai-support-test/123456"
    target_group_arn_suffixes = { api = "targetgroup/api/1", ui = "targetgroup/ui/2" }
    ecs_cluster_name          = "ai-support-test"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.alb_5xx_rate) == 1 && length(aws_cloudwatch_metric_alarm.unhealthy_targets) == 2
    error_message = "ALB 5xx and target-group alarms must be created for api and ui."
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.ecs_running_tasks) == 3
    error_message = "Running-task alarms must cover api, ui, and worker."
  }
}

run "rejects_zero_llm_error_threshold" {
  command = plan

  variables {
    llm_error_threshold = 0
  }

  expect_failures = [var.llm_error_threshold]
}
