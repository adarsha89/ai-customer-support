output "parameter_names" {
  description = "key -> full SSM parameter name."
  value       = { for k, p in aws_ssm_parameter.this : k => p.name }
}

output "parameter_arns" {
  description = "key -> SSM parameter ARN (for IAM policies)."
  value       = { for k, p in aws_ssm_parameter.this : k => p.arn }
}

output "secret_arns" {
  description = "secret name -> Secrets Manager ARN (for IAM policies / ECS secrets, step 15)."
  value       = { for k, s in aws_secretsmanager_secret.this : k => s.arn }
}

output "runtime_parameter_names" {
  description = "key -> full SSM name of the app-owned parameters (e.g. index/current)."
  value       = { for k, p in aws_ssm_parameter.runtime : k => p.name }
}

output "runtime_parameter_arns" {
  description = "key -> ARN (IAM: the worker may ssm:PutParameter on these only)."
  value       = { for k, p in aws_ssm_parameter.runtime : k => p.arn }
}
