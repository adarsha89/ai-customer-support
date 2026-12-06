output "kb_bucket" {
  value = module.storage.kb_bucket_name
}

output "index_bucket" {
  value = module.storage.index_bucket_name
}

output "parameters" {
  description = "SSM parameter names the app reads (step 14)."
  value       = module.config.parameter_names
}

output "secret_arns" {
  value = module.config.secret_arns
}

output "app_env" {
  description = "Env vars for the app/containers against LocalStack (no secret values)."
  value = {
    AWS_ENDPOINT_URL        = "http://localhost:4566" # containers: http://host.docker.internal:4566
    AWS_REGION              = var.region
    APP_KB_BUCKET           = module.storage.kb_bucket_name
    APP_INDEX_BUCKET        = module.storage.index_bucket_name
    APP_KB_INGEST_QUEUE_URL = module.messaging.kb_ingest_queue_url
    APP_INDEX_PARAMETER     = module.config.runtime_parameter_names["index/current"]
    APP_AUDIT_BUS_NAME      = module.messaging.audit_bus_name
  }
}

output "messaging" {
  description = "Queues, bus and archive (for lstk aws ... commands in the guidance)."
  value = {
    kb_ingest_queue_url = module.messaging.kb_ingest_queue_url
    kb_ingest_dlq_url   = module.messaging.kb_ingest_dlq_url
    kb_ingest_dlq_arn   = module.messaging.kb_ingest_dlq_arn
    kb_ingest_queue_arn = module.messaging.kb_ingest_queue_arn
    audit_bus           = module.messaging.audit_bus_name
    audit_archive_arn   = module.messaging.audit_archive_arn
    audit_bus_arn       = module.messaging.audit_bus_arn
    audit_log_group     = module.messaging.audit_log_group_name
    audit_queue_url     = module.messaging.audit_queue_url
  }
}

output "dns" {
  description = "LocalStack Route 53 zone and ACM certificate (test with dig @127.0.0.1 -p 53 support.localdev.test)."
  value = {
    zone_id          = module.dns.zone_id
    certificate_arns = module.dns.certificate_arns
  }
}
