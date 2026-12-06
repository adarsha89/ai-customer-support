# Private buckets:
#   kb      - the policy markdown files (source of truth for ingestion, step 14)
#   index   - Chroma index snapshots published by the ingestion worker (step 14)
#   reports - optional static evaluation reports served via CloudFront OAC (step 16)
# All buckets: versioned, all public access blocked, server-side encryption, owner-enforced ACLs.

locals {
  buckets = merge(
    {
      kb    = "${var.name_prefix}-kb"
      index = "${var.name_prefix}-index"
    },
    var.enable_reports_bucket ? { reports = "${var.name_prefix}-reports" } : {},
  )
}

resource "aws_s3_bucket" "this" {
  for_each = local.buckets

  bucket        = each.value
  force_destroy = var.force_destroy

  tags = {
    purpose     = each.key
    environment = var.environment # also on the provider's default_tags; explicit for reuse
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each = aws_s3_bucket.this

  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "this" {
  for_each = aws_s3_bucket.this

  bucket = each.value.id
  rule {
    object_ownership = "BucketOwnerEnforced" # ACLs disabled: access only through policies
  }
}

resource "aws_s3_bucket_versioning" "this" {
  for_each = aws_s3_bucket.this

  bucket = each.value.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = aws_s3_bucket.this

  bucket = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      # CMK when given (key policy, rotation, CloudTrail per decrypt); else SSE-S3.
      sse_algorithm     = var.kms_key_arn == null ? "AES256" : "aws:kms"
      kms_master_key_id = var.kms_key_arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "this" {
  for_each = aws_s3_bucket.this

  bucket = each.value.id
  rule {
    id     = "expire-noncurrent-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = var.noncurrent_version_days
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}
