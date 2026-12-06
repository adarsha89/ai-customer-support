# Module rules, checked without any cloud: mock_provider returns fake computed values.
mock_provider "aws" {}

variables {
  name_prefix = "ai-support-test"
  environment = "local"
}

run "creates_two_private_encrypted_versioned_buckets" {
  command = apply

  assert {
    condition     = length(aws_s3_bucket.this) == 2
    error_message = "Expected exactly the kb and index buckets."
  }
  assert {
    condition     = output.kb_bucket_name == "ai-support-test-kb" && output.index_bucket_name == "ai-support-test-index"
    error_message = "Bucket names must be <prefix>-kb and <prefix>-index."
  }
  assert {
    condition = alltrue([
      for b in aws_s3_bucket_public_access_block.this :
      b.block_public_acls && b.block_public_policy && b.ignore_public_acls && b.restrict_public_buckets
    ]) && length(aws_s3_bucket_public_access_block.this) == 2
    error_message = "Every bucket must block all public access."
  }
  assert {
    condition     = alltrue([for v in aws_s3_bucket_versioning.this : v.versioning_configuration[0].status == "Enabled"])
    error_message = "Every bucket must be versioned."
  }
  assert {
    condition = alltrue([
      for e in aws_s3_bucket_server_side_encryption_configuration.this :
      one(e.rule).apply_server_side_encryption_by_default[0].sse_algorithm != ""
    ]) && length(aws_s3_bucket_server_side_encryption_configuration.this) == 2
    error_message = "Every bucket must have default encryption."
  }
  assert {
    condition     = alltrue([for o in aws_s3_bucket_ownership_controls.this : o.rule[0].object_ownership == "BucketOwnerEnforced"])
    error_message = "ACLs must be disabled (BucketOwnerEnforced)."
  }
  assert {
    condition     = alltrue([for b in aws_s3_bucket.this : b.force_destroy == false])
    error_message = "force_destroy must default to false (data protection)."
  }
}

run "rejects_an_invalid_prefix" {
  command = plan
  variables {
    name_prefix = "Bad_Prefix"
  }
  expect_failures = [var.name_prefix]
}

run "rejects_an_unknown_environment" {
  command = plan
  variables {
    environment = "staging"
  }
  expect_failures = [var.environment]
}

run "uses_the_customer_managed_key_when_given" {
  command = plan
  variables {
    kms_key_arn = "arn:aws:kms:eu-central-1:111122223333:key/11111111-2222-3333-4444-555555555555"
  }

  assert {
    condition = alltrue([
      for e in aws_s3_bucket_server_side_encryption_configuration.this :
      one(e.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms"
    ])
    error_message = "With kms_key_arn, every bucket must use SSE-KMS."
  }
}

run "rejects_a_non_kms_arn" {
  command = plan
  variables {
    kms_key_arn = "arn:aws:s3:::not-a-key"
  }
  expect_failures = [var.kms_key_arn]
}

run "reports_bucket_created_when_enabled" {
  command = apply

  variables {
    enable_reports_bucket = true
  }

  assert {
    condition     = length(aws_s3_bucket.this) == 3 && output.reports_bucket_name == "ai-support-test-reports"
    error_message = "enable_reports_bucket=true must create the third private bucket."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.this["reports"].block_public_policy
    error_message = "Reports bucket must still block public policies (served only via OAC)."
  }
}
