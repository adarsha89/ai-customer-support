mock_provider "aws" {
  mock_data "aws_cloudfront_cache_policy" {
    defaults = {
      id = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
    }
  }
  mock_data "aws_cloudfront_origin_request_policy" {
    defaults = {
      id = "216adef6-5c7f-47e4-b989-5492eafa07d3"
    }
  }
  mock_data "aws_cloudfront_response_headers_policy" {
    defaults = {
      id = "67f7725c-6f97-4210-82d7-5512b31e9d03"
    }
  }
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
  mock_resource "aws_acm_certificate" {
    defaults = {
      arn = "arn:aws:acm:us-east-1:111122223333:certificate/11111111-2222-3333-4444-555555555555"
      domain_validation_options = [{
        domain_name           = "support.example.test"
        resource_record_name  = "_abc.support.example.test."
        resource_record_type  = "CNAME"
        resource_record_value = "_def.acm-validations.aws."
      }]
    }
  }
  mock_resource "aws_acm_certificate_validation" {
    defaults = {
      certificate_arn = "arn:aws:acm:us-east-1:111122223333:certificate/11111111-2222-3333-4444-555555555555"
    }
  }
  mock_resource "aws_cloudfront_distribution" {
    defaults = {
      id             = "EDFDVBD6EXAMPLE"
      arn            = "arn:aws:cloudfront::111122223333:distribution/EDFDVBD6EXAMPLE"
      domain_name    = "d111111abcdef8.cloudfront.net"
      hosted_zone_id = "Z2FDTNDATAQYW2"
    }
  }
  mock_resource "aws_wafv2_web_acl" {
    defaults = {
      arn = "arn:aws:wafv2:us-east-1:111122223333:global/webacl/ai-support-test-edge/1"
    }
  }
}

override_data {
  target = data.aws_cloudfront_cache_policy.caching_disabled
  values = { id = "cache-disabled-id" }
}

override_data {
  target = data.aws_cloudfront_cache_policy.caching_optimized
  values = { id = "cache-optimized-id" }
}

variables {
  name_prefix                         = "ai-support-test"
  domain_name                         = "support.example.test"
  zone_id                             = "Z0000000000CREATED"
  origin_domain_name                  = "origin.example.test"
  origin_verify_secret                = "test-origin-verify-secret-012345"
  reports_bucket_arn                  = "arn:aws:s3:::ai-support-test-reports"
  reports_bucket_regional_domain_name = "ai-support-test-reports.s3.eu-central-1.amazonaws.com"
}

run "cloudfront_uses_https_only_origin_oac_and_security_policies" {
  command = apply

  assert {
    condition     = one([for o in aws_cloudfront_distribution.this.origin : o.custom_origin_config[0].origin_protocol_policy if o.origin_id == "alb"]) == "https-only"
    error_message = "CloudFront must connect to the ALB over HTTPS only."
  }
  assert {
    condition     = one(one([for o in aws_cloudfront_distribution.this.origin : o.custom_header if o.origin_id == "alb"])).name == "X-Origin-Verify"
    error_message = "CloudFront must send the X-Origin-Verify header to the ALB."
  }
  assert {
    condition     = one([for o in aws_cloudfront_distribution.this.origin : o.origin_access_control_id if o.origin_id == "reports-s3"]) == aws_cloudfront_origin_access_control.reports.id
    error_message = "Reports S3 origin must use Origin Access Control (OAC)."
  }
  assert {
    condition     = aws_cloudfront_distribution.this.default_cache_behavior[0].cache_policy_id == data.aws_cloudfront_cache_policy.caching_disabled.id
    error_message = "Streamlit UI default behavior must disable caching."
  }
  assert {
    condition     = one([for b in aws_cloudfront_distribution.this.ordered_cache_behavior : b.cache_policy_id if b.path_pattern == "/reports/*"]) == data.aws_cloudfront_cache_policy.caching_optimized.id
    error_message = "/reports/* must use CachingOptimized."
  }
  assert {
    condition     = aws_cloudfront_distribution.this.viewer_certificate[0].minimum_protocol_version == "TLSv1.2_2021"
    error_message = "Viewer TLS policy must require TLS 1.2+."
  }
  assert {
    condition     = length(aws_wafv2_web_acl.this) == 0 && output.waf_acl_arn == null
    error_message = "WAF is opt-in (off by default for cost)."
  }
  assert {
    condition     = one(one(data.aws_iam_policy_document.reports_bucket.statement).condition).values[0] == aws_cloudfront_distribution.this.arn
    error_message = "Reports bucket policy must scope CloudFront access to this distribution ARN."
  }
}

run "waf_attaches_when_enabled" {
  command = apply

  variables {
    enable_waf = true
  }

  assert {
    condition     = length(aws_wafv2_web_acl.this) == 1 && aws_cloudfront_distribution.this.web_acl_id == aws_wafv2_web_acl.this[0].arn
    error_message = "Enabling WAF must attach the us-east-1 CLOUDFRONT Web ACL to the distribution."
  }
}

run "rejects_short_origin_verify_secret" {
  command = plan

  variables {
    origin_verify_secret = "too-short"
  }

  expect_failures = [var.origin_verify_secret]
}

run "rejects_low_waf_rate_limit" {
  command = plan

  variables {
    waf_rate_limit = 50
  }

  expect_failures = [var.waf_rate_limit]
}
