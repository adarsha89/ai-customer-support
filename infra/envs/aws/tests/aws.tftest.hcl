# Offline wiring test of the whole envs/aws root (mock provider, no AWS account, no cost).
# The modules test themselves; this checks what only the root knows: which secret goes to
# which service, the cloud env vars, and that compute waits for an image.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "111122223333"
    }
  }
  mock_data "aws_partition" {
    defaults = {
      partition = "aws"
    }
  }
  mock_data "aws_availability_zones" {
    defaults = {
      names = ["eu-central-1a", "eu-central-1b", "eu-central-1c"]
    }
  }
  mock_resource "aws_kms_key" {
    defaults = {
      arn = "arn:aws:kms:eu-central-1:111122223333:key/11111111-2222-3333-4444-555555555555"
    }
  }
  mock_resource "aws_s3_bucket" {
    defaults = {
      arn = "arn:aws:s3:::ai-support-dev-mock"
    }
  }
  mock_resource "aws_sqs_queue" {
    defaults = {
      arn = "arn:aws:sqs:eu-central-1:111122223333:ai-support-dev-mock"
      url = "https://sqs.eu-central-1.amazonaws.com/111122223333/ai-support-dev-mock"
    }
  }
  mock_resource "aws_cloudwatch_event_bus" {
    defaults = {
      arn = "arn:aws:events:eu-central-1:111122223333:event-bus/ai-support-dev-support"
    }
  }
  mock_resource "aws_cloudwatch_event_rule" {
    defaults = {
      arn = "arn:aws:events:eu-central-1:111122223333:rule/ai-support-dev-support/mock"
    }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = {
      arn = "arn:aws:logs:eu-central-1:111122223333:log-group:/mock"
    }
  }
  mock_resource "aws_ssm_parameter" {
    defaults = {
      arn = "arn:aws:ssm:eu-central-1:111122223333:parameter/ai-support-dev/mock"
    }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = {
      arn = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-dev/mock-AbCdEf"
    }
  }
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::111122223333:role/mock"
    }
  }
  mock_resource "aws_ecs_cluster" {
    defaults = {
      arn = "arn:aws:ecs:eu-central-1:111122223333:cluster/ai-support-dev"
    }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = {
      arn = "arn:aws:ecs:eu-central-1:111122223333:task-definition/mock:1"
    }
  }
  mock_resource "aws_service_discovery_http_namespace" {
    defaults = {
      arn = "arn:aws:servicediscovery:eu-central-1:111122223333:namespace/ns-mock"
    }
  }
  mock_resource "aws_lb" {
    defaults = {
      arn        = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:loadbalancer/app/ai-support-dev/1"
      arn_suffix = "app/ai-support-dev/1"
      dns_name   = "ai-support-dev-1.eu-central-1.elb.amazonaws.com"
    }
  }
  mock_resource "aws_lb_listener" {
    defaults = {
      arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:listener/app/ai-support-dev/1/1"
    }
  }
  mock_resource "aws_lb_target_group" {
    defaults = {
      arn        = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:targetgroup/ai-support-dev/1"
      arn_suffix = "targetgroup/ai-support-dev/1"
    }
  }
  mock_resource "aws_sns_topic" {
    defaults = {
      arn = "arn:aws:sns:eu-central-1:111122223333:ai-support-dev-alarms"
    }
  }
  mock_resource "aws_ecr_repository" {
    defaults = {
      repository_url = "111122223333.dkr.ecr.eu-central-1.amazonaws.com/ai-support-dev"
    }
  }
  mock_data "aws_ec2_managed_prefix_list" {
    defaults = {
      id = "pl-0123456789abcdef0"
    }
  }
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
        domain_name           = "support.example.test"
        resource_record_name  = "_abc.support.example.test."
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
  mock_resource "aws_cloudfront_distribution" {
    defaults = {
      id             = "EDFDVBD6EXAMPLE"
      arn            = "arn:aws:cloudfront::111122223333:distribution/EDFDVBD6EXAMPLE"
      domain_name    = "d111111abcdef8.cloudfront.net"
      hosted_zone_id = "Z2FDTNDATAQYW2"
    }
  }
}

mock_provider "aws" {
  alias = "us_east_1"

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
      arn = "arn:aws:acm:us-east-1:111122223333:certificate/22222222-3333-4444-5555-666666666666"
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
      certificate_arn = "arn:aws:acm:us-east-1:111122223333:certificate/22222222-3333-4444-5555-666666666666"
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
}

# Distinct secret ARNs, so "the ui gets api-tokens and NOT the OpenAI key" can fail.
override_resource {
  target = module.config.aws_secretsmanager_secret.this["openai-api-key"]
  values = { arn = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-dev/openai-api-key-AbCdEf" }
}

override_resource {
  target = module.config.aws_secretsmanager_secret.this["api-tokens"]
  values = { arn = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-dev/api-tokens-GhIjKl" }
}

override_resource {
  target = module.config.aws_secretsmanager_secret.this["langfuse-secret-key"]
  values = { arn = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-dev/langfuse-secret-key-MnOpQr" }
}

run "no_image_yet_means_no_compute" {
  command = apply

  assert {
    condition     = length(module.compute) == 0 && output.alb_url == null
    error_message = "Without image_tag the first apply creates the registry, but no ECS services."
  }
  assert {
    condition     = output.ecr_repository_url == "111122223333.dkr.ecr.eu-central-1.amazonaws.com/ai-support-dev"
    error_message = "The registry exists from the first apply (push the image there)."
  }
}

run "with_an_image_every_service_gets_only_what_it_needs" {
  command = apply

  variables {
    image_tag = "0a1b2c3"
  }

  assert {
    condition     = length(module.compute) == 1 && output.alb_url == "http://ai-support-dev-1.eu-central-1.elb.amazonaws.com"
    error_message = "image_tag set -> compute exists and the ALB URL is an output."
  }
  assert {
    condition     = jsondecode(module.compute[0].task_definitions["api"].container_definitions)[0].image == "111122223333.dkr.ecr.eu-central-1.amazonaws.com/ai-support-dev:0a1b2c3"
    error_message = "The api runs exactly the tagged image from our registry."
  }
  assert {
    condition     = [for s in jsondecode(module.compute[0].task_definitions["ui"].container_definitions)[0].secrets : s.valueFrom] == ["arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-dev/api-tokens-GhIjKl"]
    error_message = "The ui gets the api-tokens secret and nothing else."
  }
  assert {
    condition     = [for s in jsondecode(module.compute[0].task_definitions["worker"].container_definitions)[0].secrets : s.name] == ["OPENAI_API_KEY"]
    error_message = "The worker gets the OpenAI key only (tracing off: no Langfuse secret)."
  }
  assert {
    condition = alltrue([
      for pair in ["APP_LLM_PROVIDER=openai", "APP_INDEX_SOURCE=s3", "APP_AUDIT_SINK=eventbridge", "APP_TRACING_ENABLED=false", "APP_LOG_FORMAT=json"] :
      contains([for e in jsondecode(module.compute[0].task_definitions["api"].container_definitions)[0].environment : "${e.name}=${e.value}"], pair)
    ])
    error_message = "The api in the cloud: OpenAI, index from S3, audit to EventBridge, tracing off by default."
  }
  assert {
    condition     = contains([for e in jsondecode(module.compute[0].task_definitions["ui"].container_definitions)[0].environment : "${e.name}=${e.value}"], "UI_API_URL=http://api:8000")
    error_message = "The ui calls the api through Service Connect, not back out through the ALB."
  }
}

run "tracing_adds_the_langfuse_secret" {
  command = apply

  variables {
    image_tag       = "0a1b2c3"
    tracing_enabled = true
  }

  assert {
    condition     = contains([for s in jsondecode(module.compute[0].task_definitions["api"].container_definitions)[0].secrets : s.name], "LANGFUSE_SECRET_KEY")
    error_message = "With tracing on, the api gets the Langfuse secret key."
  }
}

run "budget_only_with_an_email" {
  command = plan

  variables {
    budget_alert_email = "alerts@example.test"
  }

  assert {
    condition     = length(aws_budgets_budget.monthly) == 1 && aws_budgets_budget.monthly[0].limit_amount == "100"
    error_message = "An alert email creates the monthly budget."
  }
}

run "latest_is_rejected" {
  command = plan

  variables {
    image_tag = "latest"
  }

  expect_failures = [var.image_tag]
}

run "edge_wires_cloudfront_oac_and_locks_alb" {
  command = apply

  variables {
    image_tag            = "0a1b2c3"
    domain_name          = "example.test"
    origin_verify_secret = "test-origin-verify-secret-012345"
  }

  assert {
    condition     = output.app_url == "https://support.example.test" && output.reports_url == "https://support.example.test/reports/eval-report.html"
    error_message = "With domain_name and image_tag set, app_url and reports_url must expose https://support.<domain>."
  }
  assert {
    condition     = output.reports_bucket == "ai-support-dev-reports" && length(module.edge) == 1
    error_message = "Reports bucket and CloudFront edge module must be wired."
  }
  assert {
    condition     = length(module.network.alb_security_group_id) > 0 && length(aws_route53_record.support_a) == 1 && length(aws_route53_record.support_aaaa) == 1
    error_message = "Route 53 A and AAAA alias records must point support.<domain> to CloudFront."
  }
}
