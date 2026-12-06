# Runtime configuration for the app:
#   - SSM Parameter Store (String) for non-secret settings: bucket names, model names...
#   - Secrets Manager secrets created WITHOUT a value. Terraform owns the secret's existence,
#     name and policy; the value is put out of band, so it never enters the state file.

resource "aws_ssm_parameter" "this" {
  for_each = var.parameters

  name        = "/${var.name_prefix}/${each.key}"
  type        = "String"
  value       = each.value
  description = "Managed by Terraform (config module). Not a secret."
}

resource "aws_secretsmanager_secret" "this" {
  for_each = var.secret_names

  name                    = "${var.name_prefix}/${each.value}"
  description             = "Value set out of band (aws secretsmanager put-secret-value); never in Terraform."
  recovery_window_in_days = var.secret_recovery_window_days
  kms_key_id              = var.kms_key_arn
}

# Deliberately no aws_secretsmanager_secret_version: a value here would be stored in state.

# Runtime parameters (step 14): Terraform creates them with a placeholder; the APP owns the
# value (e.g. index/current, flipped by the worker after each snapshot). ignore_changes on
# value: otherwise every `apply` would reset it and the next plan would show "drift".
resource "aws_ssm_parameter" "runtime" {
  for_each = var.runtime_parameters

  name        = "/${var.name_prefix}/${each.key}"
  type        = "String"
  value       = var.runtime_parameter_initial_value
  description = "Created by Terraform, value owned by the application. Not a secret."

  lifecycle {
    ignore_changes = [value]
  }
}
