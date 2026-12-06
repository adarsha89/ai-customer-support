# Step 15 compute: one image, three ECS Fargate services.
#
#   internet -> ALB :80 --/v1/*--> api :8000  (FastAPI + MCP server as a stdio subprocess)
#                       \-default-> ui  :8501 (Streamlit, sticky)  --Service Connect--> http://api:8000
#   SQS kb-ingest -> worker (no port, no load balancer)
#
# Roles, per task:
#   execution role (ECS agent): pull the image, write logs, read THIS service's secrets.
#   task role (the app's code):  api -> index snapshot + audit bus; worker -> queue, kb, index;
#                                ui -> none.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  services   = toset(["api", "ui", "worker"])

  # Writable paths on a read-only root filesystem: one ephemeral volume at /app/.data
  # (the Dockerfile's VOLUME seeds it from the image: owner app, subdirectory tmp).
  # Chroma lives under it too, so restoring a snapshot can rename inside one filesystem.
  data_dir = "/app/.data"
  platform_env = {
    AWS_REGION        = var.region
    APP_CHROMA_DIR    = "${local.data_dir}/chroma"
    APP_CHECKPOINT_DB = "${local.data_dir}/checkpoints.sqlite"
  }

  ports = {
    api = 8000
    ui  = 8501
  }

  commands = {
    api = ["fastapi", "run", "app/main.py", "--host", "0.0.0.0", "--port", "8000"]
    ui = [
      "streamlit", "run", "ui/streamlit_app.py",
      "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true",
      "--browser.gatherUsageStats=false",
    ]
    worker = ["python", "-m", "app.messaging.worker"]
  }

  health_checks = {
    api    = "http://127.0.0.1:8000/v1/health"
    ui     = "http://127.0.0.1:8501/_stcore/health"
    worker = null
  }

  # Above the API's own chat timeout, so the API answers 504 before a proxy cuts the line.
  proxy_timeout_s = var.chat_timeout_s + 30
}

# --- cluster + Service Connect namespace ----------------------------------------------------
resource "aws_ecs_cluster" "this" {
  name = var.name_prefix

  setting {
    name  = "containerInsights"
    value = var.container_insights
  }
}

resource "aws_ecs_cluster_capacity_providers" "this" {
  cluster_name       = aws_ecs_cluster.this.name
  capacity_providers = ["FARGATE"] # FARGATE_SPOT is cheaper but can be taken away (2 min notice)

  default_capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
  }
}

# Service Connect uses Cloud Map as its registry (an HTTP namespace: no Route 53 zone).
resource "aws_service_discovery_http_namespace" "this" {
  name        = var.name_prefix
  description = "Service Connect: ui -> api inside the VPC"
}

# --- logs ------------------------------------------------------------------------------------
resource "aws_cloudwatch_log_group" "this" {
  for_each = local.services

  name              = "/ecs/${var.name_prefix}/${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

# --- task definitions ------------------------------------------------------------------------
resource "aws_ecs_task_definition" "this" {
  for_each = local.services

  family                   = "${var.name_prefix}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc" # each task gets its own ENI and security group
  cpu                      = tostring(var.sizes[each.key].cpu)
  memory                   = tostring(var.sizes[each.key].memory)
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = each.key == "ui" ? null : aws_iam_role.task[each.key].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  volume {
    name = "data" # no host path on Fargate = ephemeral task storage, gone when the task stops
  }

  container_definitions = jsonencode([
    merge(
      {
        name      = each.key
        image     = var.image
        essential = true
        command   = local.commands[each.key]

        # Sorted lists: the same input always renders the same JSON (no spurious diffs).
        environment = [
          for k in sort(keys(merge(local.platform_env, var.environment[each.key]))) :
          { name = k, value = merge(local.platform_env, var.environment[each.key])[k] }
        ]
        # Resolved by the ECS agent at start (execution role); never in the task definition.
        secrets = [
          for k in sort(keys(var.secrets[each.key])) : { name = k, valueFrom = var.secrets[each.key][k] }
        ]

        readonlyRootFilesystem = true
        mountPoints            = [{ sourceVolume = "data", containerPath = local.data_dir, readOnly = false }]
        # tini as PID 1: forwards SIGTERM and reaps the MCP stdio subprocess.
        linuxParameters = { initProcessEnabled = true }
        stopTimeout     = 30 # SIGTERM -> 30 s to finish (the worker's long poll is 20 s)

        logConfiguration = {
          logDriver = "awslogs"
          options = {
            awslogs-group         = aws_cloudwatch_log_group.this[each.key].name
            awslogs-region        = var.region
            awslogs-stream-prefix = each.key
            mode                  = "non-blocking" # a slow log API must not block the app
            max-buffer-size       = "25m"
          }
        }

        portMappings = each.key == "worker" ? [] : [{
          name          = each.key # Service Connect refers to the port by name
          containerPort = local.ports[each.key]
          protocol      = "tcp"
          appProtocol   = "http"
        }]
      },
      local.health_checks[each.key] == null ? {} : {
        healthCheck = {
          command = [
            "CMD", "python", "-c",
            "import urllib.request as u; u.urlopen('${local.health_checks[each.key]}', timeout=3)",
          ]
          interval    = 15
          timeout     = 5
          retries     = 3
          startPeriod = 60 # the api restores the index and starts the MCP server first
        }
      },
    )
  ])
}

# --- services --------------------------------------------------------------------------------
resource "aws_ecs_service" "this" {
  for_each = local.services

  name            = each.key
  cluster         = aws_ecs_cluster.this.arn
  task_definition = aws_ecs_task_definition.this[each.key].arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"

  # Rolling update (default) or native ECS BLUE_GREEN for api/ui (step 17).
  deployment_controller {
    type = "ECS"
  }

  deployment_minimum_healthy_percent = var.blue_green_enabled && each.key != "worker" ? null : 100
  deployment_maximum_percent         = var.blue_green_enabled && each.key != "worker" ? null : 200

  dynamic "deployment_circuit_breaker" {
    for_each = var.blue_green_enabled && each.key != "worker" ? [] : [1]
    content {
      enable   = true
      rollback = true
    }
  }

  dynamic "deployment_configuration" {
    for_each = var.blue_green_enabled && each.key != "worker" ? [1] : []
    content {
      strategy             = "BLUE_GREEN"
      bake_time_in_minutes = var.blue_green_bake_minutes
    }
  }

  health_check_grace_period_seconds = each.key == "worker" ? null : 120
  enable_execute_command            = false # ECS Exec = a shell in production: off by default
  propagate_tags                    = "SERVICE"
  enable_ecs_managed_tags           = true

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = [var.tasks_security_group_id]
    assign_public_ip = true # no NAT gateway: outbound (ECR, AWS APIs, OpenAI) over the IGW
  }

  dynamic "load_balancer" {
    for_each = each.key == "worker" ? {} : { (each.key) = local.ports[each.key] }
    content {
      target_group_arn = aws_lb_target_group.this[load_balancer.key].arn
      container_name   = load_balancer.key
      container_port   = load_balancer.value

      dynamic "advanced_configuration" {
        for_each = var.blue_green_enabled ? [1] : []
        content {
          alternate_target_group_arn = aws_lb_target_group.green[load_balancer.key].arn
          production_listener_rule   = local.production_listener_rules[load_balancer.key]
          test_listener_rule         = local.test_listener_rules[load_balancer.key]
          role_arn                   = aws_iam_role.ecs_lb_infra[0].arn
        }
      }
    }
  }

  # api: a Service Connect *server* reachable as http://api:8000. ui: a *client* only.
  # The worker talks to nobody inside the VPC.
  dynamic "service_connect_configuration" {
    for_each = each.key == "worker" ? [] : [each.key]
    content {
      enabled   = true
      namespace = aws_service_discovery_http_namespace.this.arn

      dynamic "service" {
        for_each = each.key == "api" ? ["api"] : []
        content {
          port_name      = "api"
          discovery_name = "api"
          client_alias {
            port     = local.ports.api
            dns_name = "api"
          }
          # Explicit: a chat turn takes up to chat_timeout_s; proxy defaults are shorter.
          timeout {
            per_request_timeout_seconds = local.proxy_timeout_s
            idle_timeout_seconds        = local.proxy_timeout_s + 60
          }
        }
      }
    }
  }

  # The listener rules must exist before ECS registers targets.
  depends_on = [
    aws_lb_listener.http,
    aws_lb_listener_rule.api,
    aws_lb_listener_rule.http_ui,
    aws_lb_listener.https,
    aws_lb_listener_rule.https_api,
    aws_lb_listener_rule.https_ui,
    aws_lb_listener.test,
    aws_lb_listener_rule.test_api,
    aws_lb_listener_rule.test_ui,
    aws_iam_role_policy_attachment.ecs_lb_infra,
  ]
}
