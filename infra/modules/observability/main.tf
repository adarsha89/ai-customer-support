# Step 18 observability: SNS alarm topic, CloudWatch metric alarms (DLQ depth > 0, ALB 5xx,
# unhealthy targets, ECS running < desired, EMF LlmErrors) and a single operations dashboard.

resource "aws_sns_topic" "alarms" {
  name              = "${var.name_prefix}-alarms"
  kms_master_key_id = var.kms_key_arn
}

resource "aws_sns_topic_subscription" "email" {
  count = var.alarm_email == null ? 0 : 1

  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

locals {
  alarm_actions = [aws_sns_topic.alarms.arn]
}

# 1. Poison messages in the KB ingestion DLQ: any visible message must alert immediately.
resource "aws_cloudwatch_metric_alarm" "dlq_depth" {
  alarm_name          = "${var.name_prefix}-kb-ingest-dlq-depth"
  alarm_description   = "KB ingestion DLQ has >= 1 message (poison message or repeated ingest failure)."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = var.dlq_name
  }

  alarm_actions = local.alarm_actions
  ok_actions    = local.alarm_actions
}

# 2. LLM / Agent errors emitted via CloudWatch EMF (app/metrics.py).
resource "aws_cloudwatch_metric_alarm" "llm_errors" {
  alarm_name          = "${var.name_prefix}-llm-errors"
  alarm_description   = "Elevated /v1/chat agent or LLM errors (>= 3 in 5 minutes)."
  namespace           = var.metrics_namespace
  metric_name         = "LlmErrors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = var.llm_error_threshold
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    Service = "api"
  }

  alarm_actions = local.alarm_actions
  ok_actions    = local.alarm_actions
}

# 3. ALB 5xx rate (> 5% of requests over 2 x 1m periods) when compute is active.
resource "aws_cloudwatch_metric_alarm" "alb_5xx_rate" {
  count = var.enable_compute_alarms ? 1 : 0

  alarm_name          = "${var.name_prefix}-alb-5xx-rate"
  alarm_description   = "ALB 5xx error rate exceeded 5%."
  evaluation_periods  = 2
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "error_rate"
    expression  = "100 * (elb5xx + target5xx) / MAX([requests, 1])"
    label       = "ALB 5xx %"
    return_data = true
  }

  metric_query {
    id = "elb5xx"
    metric {
      metric_name = "HTTPCode_ELB_5XX_Count"
      namespace   = "AWS/ApplicationELB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = var.alb_arn_suffix
      }
    }
  }

  metric_query {
    id = "target5xx"
    metric {
      metric_name = "HTTPCode_Target_5XX_Count"
      namespace   = "AWS/ApplicationELB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = var.alb_arn_suffix
      }
    }
  }

  metric_query {
    id = "requests"
    metric {
      metric_name = "RequestCount"
      namespace   = "AWS/ApplicationELB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = var.alb_arn_suffix
      }
    }
  }

  alarm_actions = local.alarm_actions
  ok_actions    = local.alarm_actions
}

# 4. Unhealthy ALB targets per service (api, ui).
resource "aws_cloudwatch_metric_alarm" "unhealthy_targets" {
  for_each = var.enable_compute_alarms ? var.target_group_keys : toset([])

  alarm_name          = "${var.name_prefix}-${each.key}-unhealthy-targets"
  alarm_description   = "Target group ${each.key} has >= 1 unhealthy target."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "UnHealthyHostCount"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    LoadBalancer = var.alb_arn_suffix
    TargetGroup  = var.target_group_arn_suffixes[each.key]
  }

  alarm_actions = local.alarm_actions
  ok_actions    = local.alarm_actions
}

# 5. ECS running tasks below desired count.
resource "aws_cloudwatch_metric_alarm" "ecs_running_tasks" {
  for_each = var.enable_compute_alarms ? var.ecs_service_names : toset([])

  alarm_name          = "${var.name_prefix}-${each.key}-running-tasks-low"
  alarm_description   = "ECS service ${each.key} has fewer running tasks than desired."
  namespace           = "ECS/ContainerInsights"
  metric_name         = "RunningTaskCount"
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 2
  threshold           = var.desired_task_count
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"

  dimensions = {
    ClusterName = var.ecs_cluster_name
    ServiceName = each.key
  }

  alarm_actions = local.alarm_actions
  ok_actions    = local.alarm_actions
}

# Operations dashboard: EMF LLM/tool metrics, SQS queues, and optional ALB/ECS metrics.
resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = "${var.name_prefix}-ops"
  dashboard_body = jsonencode({
    widgets = [
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "LLM Latency (ms) & Errors (EMF)"
          region = var.region
          stat   = "p95"
          period = 60
          metrics = [
            [var.metrics_namespace, "LlmLatencyMs", "Service", "api", { stat = "p50", label = "p50 ms" }],
            ["...", { stat = "p95", label = "p95 ms" }],
            [var.metrics_namespace, "LlmErrors", "Service", "api", { stat = "Sum", yAxis = "right" }],
          ]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "Tool Calls & Errors (EMF)"
          region = var.region
          stat   = "Sum"
          period = 60
          metrics = [
            [var.metrics_namespace, "ToolCalls", "Service", "api"],
            [var.metrics_namespace, "ToolErrors", "Service", "api"],
          ]
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 12
        height = 6
        properties = {
          title  = "KB Ingestion Queue & DLQ Depth"
          region = var.region
          stat   = "Sum"
          period = 60
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.ingest_queue_name],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.dlq_name],
          ]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 6
        width  = 12
        height = 6
        properties = {
          title  = "ALB Requests & 5xx"
          region = var.region
          stat   = "Sum"
          period = 60
          metrics = var.alb_arn_suffix == null ? [] : [
            ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", var.alb_arn_suffix],
            ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "LoadBalancer", var.alb_arn_suffix],
            ["AWS/ApplicationELB", "HTTPCode_ELB_5XX_Count", "LoadBalancer", var.alb_arn_suffix],
          ]
        }
      },
    ]
  })
}
