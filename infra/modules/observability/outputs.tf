output "alarm_topic_arn" {
  value = aws_sns_topic.alarms.arn
}

output "dashboard_name" {
  value = aws_cloudwatch_dashboard.this.dashboard_name
}

output "dlq_alarm_name" {
  value = aws_cloudwatch_metric_alarm.dlq_depth.alarm_name
}
