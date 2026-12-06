output "state_bucket" {
  description = "Put this in infra/envs/aws/backend.hcl."
  value       = aws_s3_bucket.state.bucket
}

output "state_kms_key_arn" {
  description = "Optional: kms_key_id in backend.hcl to pin the backend to this key."
  value       = aws_kms_key.state.arn
}

output "github_oidc_provider_arn" {
  value = one(aws_iam_openid_connect_provider.github[*].arn)
}

output "github_deploy_role_arn" {
  description = "Set as GitHub repository/environment secret AWS_DEPLOY_ROLE_ARN."
  value       = one(aws_iam_role.github_deploy[*].arn)
}

output "github_plan_role_arn" {
  description = "Set as GitHub repository variable AWS_PLAN_ROLE_ARN for PR terraform plan."
  value       = one(aws_iam_role.github_plan[*].arn)
}
