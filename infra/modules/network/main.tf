# Step 15 network. Cost-first layout:
#
#   internet --IGW--> public subnet AZ a / AZ b
#                       ALB (sg: alb)  --8000/8501-->  Fargate tasks (sg: tasks, public IP)
#                                                        |  egress 443 only (AWS APIs, ECR, OpenAI)
#
# No NAT gateway (~USD 32+/month each) and no VPC endpoints (~USD 7/month each per AZ): the
# tasks get a public IPv4 so they can reach ECR, Secrets Manager, SQS, ... over the internet.
# Inbound is still closed: the tasks' security group accepts traffic ONLY from the ALB's
# security group (and from each other for Service Connect). Production would put the tasks in
# private subnets behind NAT or endpoints, so a misconfigured security group can't expose them.

data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  azs = slice(data.aws_availability_zones.available.names, 0, var.az_count)
}

resource "aws_vpc" "this" {
  cidr_block           = var.cidr_block
  enable_dns_support   = true # needed by Service Connect / Cloud Map and the AWS SDK endpoints
  enable_dns_hostnames = true

  tags = { Name = var.name_prefix }
}

# Take every rule away from the VPC's default security group: anything launched without an
# explicit security group gets no network access instead of "all traffic within the VPC".
resource "aws_default_security_group" "this" {
  vpc_id = aws_vpc.this.id
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = var.name_prefix }
}

resource "aws_subnet" "public" {
  count = var.az_count

  vpc_id            = aws_vpc.this.id
  availability_zone = local.azs[count.index]
  # /16 -> /20 per subnet (4096 addresses): room for more subnets (private ones) later.
  cidr_block = cidrsubnet(var.cidr_block, 4, count.index)
  # No automatic public IPs for everything in the subnet: the ECS service asks for one
  # explicitly (assign_public_ip), so nothing else gets one by accident.
  map_public_ip_on_launch = false

  tags = { Name = "${var.name_prefix}-public-${local.azs[count.index]}", tier = "public" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name_prefix}-public" }
}

resource "aws_route" "public_internet" {
  route_table_id         = aws_route_table.public.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}

resource "aws_route_table_association" "public" {
  count = var.az_count

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# --- Security groups -----------------------------------------------------------------------
# One rule per resource (aws_vpc_security_group_*_rule): inline `ingress {}` blocks and the old
# aws_security_group_rule fight each other and can't hold a description/tags per rule.

resource "aws_security_group" "alb" {
  name        = "${var.name_prefix}-alb"
  description = "Public load balancer"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  for_each = toset(var.alb_ingress_cidrs)

  security_group_id = aws_security_group.alb.id
  description       = "HTTP from the internet (step 16: CloudFront only, HTTPS)"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = each.value
}

# Step 16: when CloudFront sits in front of the ALB, allow HTTPS only from AWS's managed
# CloudFront origin-facing IP prefix list (combined with X-Origin-Verify on the ALB).
data "aws_ec2_managed_prefix_list" "cloudfront" {
  count = var.allow_cloudfront_origin_facing ? 1 : 0
  name  = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_vpc_security_group_ingress_rule" "alb_https_cloudfront" {
  count = var.allow_cloudfront_origin_facing ? 1 : 0

  security_group_id = aws_security_group.alb.id
  description       = "HTTPS from CloudFront origin-facing IPs only"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront[0].id
}

resource "aws_vpc_security_group_egress_rule" "alb_to_tasks" {
  for_each = toset([for p in var.app_ports : tostring(p)])

  security_group_id            = aws_security_group.alb.id
  description                  = "ALB -> tasks on ${each.value}"
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  referenced_security_group_id = aws_security_group.tasks.id
}

resource "aws_security_group" "tasks" {
  name        = "${var.name_prefix}-tasks"
  description = "ECS tasks: inbound only from the ALB and from each other"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_alb" {
  for_each = toset([for p in var.app_ports : tostring(p)])

  security_group_id            = aws_security_group.tasks.id
  description                  = "From the ALB on ${each.value}"
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  referenced_security_group_id = aws_security_group.alb.id
}

# Service Connect: ui -> api goes from one task to another (through the Envoy sidecar).
resource "aws_vpc_security_group_ingress_rule" "tasks_from_tasks" {
  for_each = toset([for p in var.internal_ports : tostring(p)])

  security_group_id            = aws_security_group.tasks.id
  description                  = "Service Connect between tasks on ${each.value}"
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  referenced_security_group_id = aws_security_group.tasks.id
}

resource "aws_vpc_security_group_egress_rule" "tasks_to_tasks" {
  for_each = toset([for p in var.internal_ports : tostring(p)])

  security_group_id            = aws_security_group.tasks.id
  description                  = "Service Connect between tasks on ${each.value}"
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
  referenced_security_group_id = aws_security_group.tasks.id
}

# HTTPS out only: ECR, S3, SQS, SSM, Secrets Manager, EventBridge, CloudWatch Logs, OpenAI,
# Langfuse. DNS uses the VPC resolver, which security groups don't filter.
resource "aws_vpc_security_group_egress_rule" "tasks_https" {
  security_group_id = aws_security_group.tasks.id
  description       = "HTTPS to AWS APIs and the LLM provider (no NAT: over the internet)"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

# --- Step 18: VPC Flow Logs (closes Trivy AWS-0178 when enabled) ---------------------------
resource "aws_cloudwatch_log_group" "flow_logs" {
  count = var.enable_vpc_flow_logs ? 1 : 0

  name              = "/aws/vpc/${var.name_prefix}/flow-logs"
  retention_in_days = var.flow_log_retention_days
  kms_key_id        = var.flow_log_kms_key_arn
}

data "aws_iam_policy_document" "flow_logs_trust" {
  count = var.enable_vpc_flow_logs ? 1 : 0

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["vpc-flow-logs.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "flow_logs" {
  count = var.enable_vpc_flow_logs ? 1 : 0

  name               = "${var.name_prefix}-vpc-flow-logs"
  assume_role_policy = data.aws_iam_policy_document.flow_logs_trust[0].json
}

data "aws_iam_policy_document" "flow_logs_write" {
  count = var.enable_vpc_flow_logs ? 1 : 0

  statement {
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogGroups",
      "logs:DescribeLogStreams",
    ]
    resources = ["${aws_cloudwatch_log_group.flow_logs[0].arn}:*"]
  }
}

resource "aws_iam_role_policy" "flow_logs" {
  count = var.enable_vpc_flow_logs ? 1 : 0

  name   = "write-flow-logs"
  role   = aws_iam_role.flow_logs[0].id
  policy = data.aws_iam_policy_document.flow_logs_write[0].json
}

resource "aws_flow_log" "this" {
  count = var.enable_vpc_flow_logs ? 1 : 0

  iam_role_arn         = aws_iam_role.flow_logs[0].arn
  log_destination      = aws_cloudwatch_log_group.flow_logs[0].arn
  log_destination_type = "cloud-watch-logs"
  traffic_type         = "REJECT"
  vpc_id               = aws_vpc.this.id
}
