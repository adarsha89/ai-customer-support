mock_provider "aws" {
  mock_data "aws_route53_zone" {
    defaults = {
      zone_id      = "Z0000000000EXISTING"
      name_servers = ["ns-1.awsdns-01.org", "ns-2.awsdns-02.net"]
    }
  }
  mock_resource "aws_route53_zone" {
    defaults = {
      zone_id      = "Z0000000000CREATED"
      name_servers = ["ns-10.awsdns-10.com", "ns-20.awsdns-20.co.uk"]
    }
  }
  mock_resource "aws_acm_certificate" {
    defaults = {
      arn = "arn:aws:acm:eu-central-1:111122223333:certificate/11111111-2222-3333-4444-555555555555"
      domain_validation_options = [{
        domain_name           = "origin.example.test"
        resource_record_name  = "_abc.origin.example.test."
        resource_record_type  = "CNAME"
        resource_record_value = "_def.acm-validations.aws."
      }]
    }
  }
  mock_resource "aws_acm_certificate_validation" {
    defaults = {
      certificate_arn = "arn:aws:acm:eu-central-1:111122223333:certificate/11111111-2222-3333-4444-555555555555"
    }
  }
}

variables {
  zone_name    = "example.test"
  cert_domains = ["origin.example.test"]
  alias_records = {
    "support.example.test" = {
      dns_name = "d111111abcdef8.cloudfront.net"
      zone_id  = "Z2FDTNDATAQYW2"
    }
  }
}

run "creates_zone_validated_cert_and_dual_stack_aliases" {
  command = apply

  assert {
    condition     = output.zone_id == "Z0000000000CREATED"
    error_message = "create_zone=true should create a hosted zone."
  }
  assert {
    condition     = aws_acm_certificate.this["origin.example.test"].validation_method == "DNS"
    error_message = "Certificates must use DNS validation."
  }
  assert {
    condition     = length(aws_route53_record.cert_validation) == 1 && length(aws_acm_certificate_validation.this) == 1
    error_message = "Validation record and validation blocker must both be created."
  }
  assert {
    condition     = aws_route53_record.alias_a["support.example.test"].type == "A" && aws_route53_record.alias_aaaa["support.example.test"].type == "AAAA"
    error_message = "CloudFront alias must create both A and AAAA records."
  }
}

run "can_reuse_existing_zone" {
  command = apply

  variables {
    create_zone = false
  }

  assert {
    condition     = length(aws_route53_zone.this) == 0 && output.zone_id == "Z0000000000EXISTING"
    error_message = "create_zone=false must look up the existing hosted zone."
  }
}

run "rejects_invalid_zone_name" {
  command = plan

  variables {
    zone_name = "not a domain!"
  }

  expect_failures = [var.zone_name]
}
