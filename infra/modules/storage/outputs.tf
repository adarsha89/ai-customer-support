output "kb_bucket_name" {
  description = "Knowledge-base bucket (APP_KB_BUCKET in step 14)."
  value       = aws_s3_bucket.this["kb"].bucket
}

output "kb_bucket_arn" {
  description = "Knowledge-base bucket ARN (for IAM policies and S3 notifications)."
  value       = aws_s3_bucket.this["kb"].arn
}

output "index_bucket_name" {
  description = "Index snapshot bucket (APP_INDEX_BUCKET in step 14)."
  value       = aws_s3_bucket.this["index"].bucket
}

output "index_bucket_arn" {
  description = "Index snapshot bucket ARN."
  value       = aws_s3_bucket.this["index"].arn
}

output "reports_bucket_name" {
  description = "Static evaluation reports bucket (served via CloudFront OAC in step 16)."
  value       = try(aws_s3_bucket.this["reports"].bucket, null)
}

output "reports_bucket_arn" {
  value = try(aws_s3_bucket.this["reports"].arn, null)
}

output "reports_bucket_regional_domain_name" {
  value = try(aws_s3_bucket.this["reports"].bucket_regional_domain_name, null)
}
