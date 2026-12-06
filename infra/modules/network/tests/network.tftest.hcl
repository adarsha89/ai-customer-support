# Offline (mock provider): the layout and, above all, who may talk to whom.
mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = {
      names = ["eu-central-1a", "eu-central-1b", "eu-central-1c"]
    }
  }
  mock_data "aws_ec2_managed_prefix_list" {
    defaults = {
      id = "pl-0123456789abcdef0"
    }
  }
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = {
      arn = "arn:aws:logs:eu-central-1:111122223333:log-group:/aws/vpc/ai-support-test/flow-logs"
    }
  }
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::111122223333:role/ai-support-test-vpc-flow-logs"
    }
  }
}

# Distinct ids, so "references the OTHER group" assertions can't pass by accident.
override_resource {
  target = aws_security_group.alb
  values = { id = "sg-0alb000000000000" }
}

override_resource {
  target = aws_security_group.tasks
  values = { id = "sg-0tasks0000000000" }
}

variables {
  name_prefix = "ai-support-test"
}

run "two_public_subnets_in_two_azs" {
  command = apply

  assert {
    condition     = length(aws_subnet.public) == 2 && length(distinct(aws_subnet.public[*].availability_zone)) == 2
    error_message = "An ALB needs subnets in two different AZs."
  }
  assert {
    condition     = aws_subnet.public[0].cidr_block == "10.20.0.0/20" && aws_subnet.public[1].cidr_block == "10.20.16.0/20"
    error_message = "Subnets must be consecutive /20s of the VPC range."
  }
  assert {
    condition     = alltrue([for s in aws_subnet.public : s.map_public_ip_on_launch == false])
    error_message = "Only the ECS service may ask for a public IP (assign_public_ip), not the whole subnet."
  }
  assert {
    condition     = aws_route.public_internet.destination_cidr_block == "0.0.0.0/0"
    error_message = "Public subnets route to the internet gateway."
  }
}

run "tasks_accept_traffic_only_from_the_alb_and_each_other" {
  command = apply

  assert {
    condition     = alltrue([for r in aws_vpc_security_group_ingress_rule.tasks_from_alb : r.referenced_security_group_id == aws_security_group.alb.id && r.cidr_ipv4 == null])
    error_message = "Tasks must accept app traffic only from the ALB's security group, never from a CIDR."
  }
  assert {
    condition     = toset(keys(aws_vpc_security_group_ingress_rule.tasks_from_alb)) == toset(["8000", "8501"])
    error_message = "The ALB reaches the api (8000) and the ui (8501)."
  }
  assert {
    condition     = alltrue([for r in aws_vpc_security_group_ingress_rule.tasks_from_tasks : r.referenced_security_group_id == aws_security_group.tasks.id])
    error_message = "Task-to-task traffic (Service Connect) must reference the tasks' own group."
  }
  assert {
    condition     = keys(aws_vpc_security_group_ingress_rule.tasks_from_tasks) == ["8000"]
    error_message = "Only the api port is reachable between tasks."
  }
  assert {
    condition     = aws_vpc_security_group_egress_rule.tasks_https.from_port == 443 && aws_vpc_security_group_egress_rule.tasks_https.to_port == 443
    error_message = "Tasks may only go out on 443."
  }
  assert {
    condition     = alltrue([for r in aws_vpc_security_group_egress_rule.alb_to_tasks : r.referenced_security_group_id == aws_security_group.tasks.id])
    error_message = "The ALB may only send to the tasks' group."
  }
}

run "alb_ingress_can_be_narrowed" {
  command = plan

  variables {
    alb_ingress_cidrs = ["203.0.113.0/24"]
  }

  assert {
    condition     = keys(aws_vpc_security_group_ingress_rule.alb_http) == ["203.0.113.0/24"]
    error_message = "alb_ingress_cidrs must be the only sources allowed into the ALB."
  }
}

run "one_az_is_rejected" {
  command = plan

  variables {
    az_count = 1
  }

  expect_failures = [var.az_count]
}

run "small_vpc_range_is_rejected" {
  command = plan

  variables {
    cidr_block = "10.20.0.0/24"
  }

  expect_failures = [var.cidr_block]
}

run "cloudfront_prefix_list_locks_alb_to_https" {
  command = apply

  variables {
    alb_ingress_cidrs              = []
    allow_cloudfront_origin_facing = true
  }

  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.alb_http) == 0
    error_message = "With CloudFront in front, HTTP port 80 ingress must be closed."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.alb_https_cloudfront[0].prefix_list_id == "pl-0123456789abcdef0" && aws_vpc_security_group_ingress_rule.alb_https_cloudfront[0].from_port == 443
    error_message = "ALB ingress must allow TCP 443 from the CloudFront managed prefix list."
  }
}

run "vpc_flow_logs_enabled_when_requested" {
  command = apply

  variables {
    enable_vpc_flow_logs = true
  }

  assert {
    condition     = length(aws_flow_log.this) == 1 && aws_flow_log.this[0].traffic_type == "REJECT"
    error_message = "VPC flow logs must log REJECT traffic to CloudWatch Logs."
  }
}
