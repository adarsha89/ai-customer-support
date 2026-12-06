output "zone_id" {
  value = local.zone_id
}

output "name_servers" {
  description = "Delegate to these NS records when the domain registrar is outside Route 53."
  value       = local.name_servers
}

output "certificate_arns" {
  description = "Validated (or issued when wait_for_validation=false) ACM certificate ARNs keyed by domain."
  value = {
    for d in var.cert_domains : d => (
      var.wait_for_validation
      ? aws_acm_certificate_validation.this[d].certificate_arn
      : aws_acm_certificate.this[d].arn
    )
  }
}
