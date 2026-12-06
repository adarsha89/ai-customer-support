mock_provider "aws" {}

variables {
  name_prefix = "ai-support-test"
  parameters = {
    "s3/kb-bucket"   = "ai-support-test-kb"
    "llm/chat-model" = "qwen2.5:14b-instruct"
  }
  secret_names                = ["openai-api-key"]
  secret_recovery_window_days = 0
}

run "parameters_are_plain_strings_under_the_prefix" {
  command = apply

  assert {
    condition     = output.parameter_names["llm/chat-model"] == "/ai-support-test/llm/chat-model"
    error_message = "Parameters must live under /<prefix>/<key>."
  }
  assert {
    condition     = alltrue([for p in aws_ssm_parameter.this : p.type == "String"])
    error_message = "Only non-secret String parameters are managed here."
  }
}

run "secrets_are_created_empty" {
  command = apply

  assert {
    condition     = aws_secretsmanager_secret.this["openai-api-key"].name == "ai-support-test/openai-api-key"
    error_message = "Secret name must be <prefix>/<name>."
  }
  assert {
    condition     = length(output.secret_arns) == 1
    error_message = "One secret expected."
  }
}

run "rejects_a_secret_in_parameters" {
  command = plan
  variables {
    parameters = { "openai-api-key" = "sk-should-never-be-here" }
  }
  expect_failures = [var.parameters]
}

run "rejects_an_invalid_recovery_window" {
  command = plan
  variables {
    secret_recovery_window_days = 3
  }
  expect_failures = [var.secret_recovery_window_days]
}

run "runtime_parameters_start_as_placeholder" {
  command = apply
  variables {
    runtime_parameters = ["index/current"]
  }

  assert {
    condition     = output.runtime_parameter_names["index/current"] == "/ai-support-test/index/current"
    error_message = "Runtime parameters live under /<prefix>/<key>."
  }
  assert {
    condition     = aws_ssm_parameter.runtime["index/current"].value == "none"
    error_message = "Placeholder value must match NO_SNAPSHOT in app/messaging/index_snapshot.py."
  }
}

run "rejects_an_invalid_runtime_parameter_key" {
  command = plan
  variables {
    runtime_parameters = ["Index Current"]
  }
  expect_failures = [var.runtime_parameters]
}
