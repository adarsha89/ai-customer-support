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

output "ecr_repository_url" {
  description = "docker buildx build --platform linux/arm64 -t <this>:<git sha> --push ."
  value       = module.registry.repository_url
}

output "alb_url" {
  description = "HTTP until step 16. null until image_tag is set."
  value       = one([for c in module.compute : "http://${c.alb_dns_name}"])
}

output "ecs_cluster" {
  value = one(module.compute[*].cluster_name)
}

output "ecs_services" {
  description = "aws ecs wait services-stable --cluster <ecs_cluster> --services <these>"
  value       = one(module.compute[*].service_names)
}

output "app_env" {
  description = "Env vars for the app on AWS (no secret values; the SDK uses the default endpoint)."
  value = {
    AWS_REGION              = var.region
    APP_KB_BUCKET           = module.storage.kb_bucket_name
    APP_INDEX_BUCKET        = module.storage.index_bucket_name
    APP_KB_INGEST_QUEUE_URL = module.messaging.kb_ingest_queue_url
    APP_INDEX_PARAMETER     = module.config.runtime_parameter_names["index/current"]
    APP_AUDIT_BUS_NAME      = module.messaging.audit_bus_name
  }
}

output "app_url" {
  description = "HTTPS URL through CloudFront when domain_name + image_tag are set."
  value       = local.edge_enabled ? "https://${local.support_fqdn}" : null
}

output "reports_url" {
  description = "Static evaluation reports URL served via CloudFront OAC."
  value       = local.edge_enabled ? "https://${local.support_fqdn}/reports/eval-report.html" : null
}

output "reports_bucket" {
  value = module.storage.reports_bucket_name
}

output "name_servers" {
  description = "Delegate these NS records at your domain registrar if create_hosted_zone=true."
  value       = one(module.dns[*].name_servers)
}

output "cloudfront_distribution_id" {
  value = one(module.edge[*].distribution_id)
}

output "ops_dashboard_name" {
  value = module.observability.dashboard_name
}

output "alarm_topic_arn" {
  value = module.observability.alarm_topic_arn
}
