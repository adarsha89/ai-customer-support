# Two roles per task, on purpose:
#   execution role = what ECS needs to START the task (pull image, write logs, fetch secrets);
#   task role      = what the APP may do once running.
# The app never gets the secrets-read permission, and the ECS agent never gets the app's.

# Confused-deputy protection: only ECS tasks of THIS account may assume the roles.
data "aws_iam_policy_document" "ecs_tasks_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:ecs:${var.region}:${local.account_id}:*"]
    }
  }
}

# --- execution roles (one per service: each reads only its own secrets) ----------------------
resource "aws_iam_role" "execution" {
  for_each = local.services

  name               = "${var.name_prefix}-${each.key}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

# AWS-managed: ECR pull + CloudWatch Logs writes. Nothing else.
resource "aws_iam_role_policy_attachment" "execution" {
  for_each = local.services

  role       = aws_iam_role.execution[each.key].name
  policy_arn = "arn:${local.partition}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution_secrets" {
  for_each = { for svc, s in var.secrets : svc => s if length(s) > 0 }

  statement {
    sid       = "ReadThisServicesSecrets"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = sort(distinct(values(each.value)))
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  for_each = data.aws_iam_policy_document.execution_secrets

  name   = "secrets"
  role   = aws_iam_role.execution[each.key].id
  policy = each.value.json
}

# --- task roles (the app) --------------------------------------------------------------------
resource "aws_iam_role" "task" {
  for_each = toset(["api", "worker"]) # the ui calls only the api: no AWS access at all

  name               = "${var.name_prefix}-${each.key}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

# api: load the index snapshot at startup (14a), publish audit events (14b, from the MCP
# subprocess, which inherits the task role's credentials).
data "aws_iam_policy_document" "api" {
  statement {
    sid       = "ReadIndexPointer"
    actions   = ["ssm:GetParameter"]
    resources = [var.index_parameter_arn]
  }
  statement {
    sid       = "ReadIndexSnapshots"
    actions   = ["s3:GetObject"]
    resources = ["${var.index_bucket_arn}/index/*"]
  }
  statement {
    sid       = "PublishAuditEvents"
    actions   = ["events:PutEvents"]
    resources = [var.audit_bus_arn]
  }
  statement {
    sid       = "DecryptSnapshots"
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com"]
    }
  }
}

# worker: consume kb-ingest, mirror the kb bucket, publish snapshots, flip the pointer.
data "aws_iam_policy_document" "worker" {
  statement {
    sid = "ConsumeKbIngest"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:ChangeMessageVisibility",
      "sqs:GetQueueAttributes",
    ]
    resources = [var.kb_ingest_queue_arn]
  }
  statement {
    sid       = "ListKnowledgeBase"
    actions   = ["s3:ListBucket"]
    resources = [var.kb_bucket_arn]
  }
  statement {
    sid       = "ReadKnowledgeBase"
    actions   = ["s3:GetObject"]
    resources = ["${var.kb_bucket_arn}/*"]
  }
  statement {
    sid       = "WriteIndexSnapshots"
    actions   = ["s3:PutObject"]
    resources = ["${var.index_bucket_arn}/index/*"]
  }
  statement {
    sid       = "ReadAndFlipIndexPointer"
    actions   = ["ssm:GetParameter", "ssm:PutParameter"]
    resources = [var.index_parameter_arn]
  }
  statement {
    sid       = "UseDataKeyForS3AndSqs"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com", "sqs.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "task" {
  for_each = {
    api    = data.aws_iam_policy_document.api.json
    worker = data.aws_iam_policy_document.worker.json
  }

  name   = "app"
  role   = aws_iam_role.task[each.key].id
  policy = each.value
}

# Step 17: ECS Infrastructure Role for Load Balancers (manages ALB listener rules during blue/green).
data "aws_iam_policy_document" "ecs_lb_infra_trust" {
  count = var.blue_green_enabled ? 1 : 0

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "ecs_lb_infra" {
  count = var.blue_green_enabled ? 1 : 0

  name               = "${var.name_prefix}-ecs-lb-infra"
  assume_role_policy = data.aws_iam_policy_document.ecs_lb_infra_trust[0].json
}

resource "aws_iam_role_policy_attachment" "ecs_lb_infra" {
  count = var.blue_green_enabled ? 1 : 0

  role       = aws_iam_role.ecs_lb_infra[0].name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonECSInfrastructureRolePolicyForLoadBalancers"
}
