output "distribution_id" {
  value = aws_cloudfront_distribution.this.id
}

output "distribution_arn" {
  value = aws_cloudfront_distribution.this.arn
}

output "distribution_domain_name" {
  value = aws_cloudfront_distribution.this.domain_name
}

output "distribution_hosted_zone_id" {
  value = aws_cloudfront_distribution.this.hosted_zone_id
}

output "viewer_certificate_arn" {
  value = aws_acm_certificate_validation.viewer.certificate_arn
}

output "waf_acl_arn" {
  value = one(aws_wafv2_web_acl.this[*].arn)
}

output "reports_bucket_policy_json" {
  description = "S3 bucket policy allowing only this CloudFront distribution to read via OAC."
  value       = data.aws_iam_policy_document.reports_bucket.json
}
