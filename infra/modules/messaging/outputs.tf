output "kb_ingest_queue_url" {
  value = aws_sqs_queue.kb_ingest.url
}

output "kb_ingest_queue_arn" {
  value = aws_sqs_queue.kb_ingest.arn
}

output "kb_ingest_dlq_url" {
  value = aws_sqs_queue.kb_ingest_dlq.url
}

output "kb_ingest_dlq_arn" {
  value = aws_sqs_queue.kb_ingest_dlq.arn
}

output "audit_bus_name" {
  value = aws_cloudwatch_event_bus.support.name
}

output "audit_bus_arn" {
  value = aws_cloudwatch_event_bus.support.arn
}

output "audit_archive_name" {
  value = aws_cloudwatch_event_archive.audit.name
}

output "audit_archive_arn" {
  value = aws_cloudwatch_event_archive.audit.arn
}

output "audit_log_group_name" {
  value = aws_cloudwatch_log_group.audit.name
}

output "audit_queue_url" {
  value = aws_sqs_queue.audit.url
}

output "kb_ingest_queue_name" {
  value = aws_sqs_queue.kb_ingest.name
}

output "kb_ingest_dlq_name" {
  value = aws_sqs_queue.kb_ingest_dlq.name
}
