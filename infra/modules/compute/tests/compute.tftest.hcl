# Offline (mock provider). What must never regress: who can do what (roles, secrets), how
# traffic is routed, and that a bad deployment rolls itself back.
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
  # The provider validates ARNs: give every resource type a valid default.
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::111122223333:role/mock"
    }
  }
  mock_resource "aws_ecs_cluster" {
    defaults = {
      arn = "arn:aws:ecs:eu-central-1:111122223333:cluster/ai-support-test"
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
      arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:loadbalancer/app/ai-support-test/1"
    }
  }
  mock_resource "aws_lb_target_group" {
    defaults = {
      arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:targetgroup/ai-support-test-mock/1"
    }
  }
  mock_resource "aws_lb_listener" {
    defaults = {
      arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:listener/app/ai-support-test/1/1"
    }
  }
  mock_resource "aws_lb_listener_rule" {
    defaults = {
      arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:listener-rule/app/ai-support-test/1/1/1"
    }
  }
}

# Distinct target group ARNs: "the /v1/* rule forwards to the api group" must be able to fail.
override_resource {
  target = aws_lb_target_group.this["api"]
  values = { arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:targetgroup/ai-support-test-api/1" }
}

override_resource {
  target = aws_lb_target_group.this["ui"]
  values = { arn = "arn:aws:elasticloadbalancing:eu-central-1:111122223333:targetgroup/ai-support-test-ui/2" }
}

variables {
  name_prefix             = "ai-support-test"
  region                  = "eu-central-1"
  vpc_id                  = "vpc-0123456789abcdef0"
  subnet_ids              = ["subnet-0aaaaaaaaaaaaaaaa", "subnet-0bbbbbbbbbbbbbbbb"]
  alb_security_group_id   = "sg-0alb000000000000"
  tasks_security_group_id = "sg-0tasks0000000000"
  image                   = "111122223333.dkr.ecr.eu-central-1.amazonaws.com/ai-support-test:0a1b2c3"

  environment = {
    api    = { APP_LLM_PROVIDER = "openai", APP_INDEX_SOURCE = "s3" }
    ui     = { UI_API_URL = "http://api:8000" }
    worker = { APP_LLM_PROVIDER = "openai" }
  }
  secrets = {
    api    = { OPENAI_API_KEY = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-test/openai-api-key-AbCdEf", APP_API_TOKENS = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-test/api-tokens-GhIjKl" }
    ui     = { APP_API_TOKENS = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-test/api-tokens-GhIjKl" }
    worker = { OPENAI_API_KEY = "arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-test/openai-api-key-AbCdEf" }
  }

  kms_key_arn         = "arn:aws:kms:eu-central-1:111122223333:key/11111111-2222-3333-4444-555555555555"
  kb_bucket_arn       = "arn:aws:s3:::ai-support-test-kb"
  index_bucket_arn    = "arn:aws:s3:::ai-support-test-index"
  kb_ingest_queue_arn = "arn:aws:sqs:eu-central-1:111122223333:ai-support-test-kb-ingest"
  audit_bus_arn       = "arn:aws:events:eu-central-1:111122223333:event-bus/ai-support-test-support"
  index_parameter_arn = "arn:aws:ssm:eu-central-1:111122223333:parameter/ai-support-test/index/current"
}

run "containers_are_locked_down_and_secrets_come_from_secrets_manager" {
  command = apply

  assert {
    condition = alltrue([
      for svc, td in aws_ecs_task_definition.this :
      jsondecode(td.container_definitions)[0].readonlyRootFilesystem == true
    ])
    error_message = "Every container runs with a read-only root filesystem."
  }
  assert {
    condition = alltrue([
      for svc, td in aws_ecs_task_definition.this :
      jsondecode(td.container_definitions)[0].mountPoints[0].containerPath == "/app/.data"
    ])
    error_message = "The only writable path is the /app/.data volume."
  }
  assert {
    condition = (
      [for s in jsondecode(aws_ecs_task_definition.this["api"].container_definitions)[0].secrets : s.name] == ["APP_API_TOKENS", "OPENAI_API_KEY"]
      && alltrue([for s in jsondecode(aws_ecs_task_definition.this["api"].container_definitions)[0].secrets : startswith(s.valueFrom, "arn:aws:secretsmanager:")])
    )
    error_message = "The api's secrets are injected with valueFrom (Secrets Manager ARNs), never as values."
  }
  assert {
    condition     = !contains([for e in jsondecode(aws_ecs_task_definition.this["api"].container_definitions)[0].environment : e.name], "OPENAI_API_KEY")
    error_message = "A secret must never appear in the plain environment."
  }
  assert {
    condition     = contains([for e in jsondecode(aws_ecs_task_definition.this["api"].container_definitions)[0].environment : "${e.name}=${e.value}"], "APP_CHROMA_DIR=/app/.data/chroma")
    error_message = "Chroma must live on the writable volume (snapshot restore renames inside it)."
  }
  assert {
    condition     = alltrue([for svc, td in aws_ecs_task_definition.this : td.runtime_platform[0].cpu_architecture == "ARM64"])
    error_message = "Default architecture is ARM64 (Graviton)."
  }
  assert {
    condition     = aws_ecs_task_definition.this["ui"].task_role_arn == null
    error_message = "The ui calls only the api: it gets no task role (no AWS access)."
  }
  assert {
    condition     = length(jsondecode(aws_ecs_task_definition.this["worker"].container_definitions)[0].portMappings) == 0
    error_message = "The worker listens on no port."
  }
}

run "each_execution_role_reads_only_its_own_secrets" {
  command = apply

  assert {
    condition     = toset(data.aws_iam_policy_document.execution_secrets["ui"].statement[0].resources) == toset(["arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-test/api-tokens-GhIjKl"])
    error_message = "The ui may read the api-tokens secret only (not the OpenAI key)."
  }
  assert {
    condition     = toset(data.aws_iam_policy_document.execution_secrets["worker"].statement[0].resources) == toset(["arn:aws:secretsmanager:eu-central-1:111122223333:secret:ai-support-test/openai-api-key-AbCdEf"])
    error_message = "The worker may read the OpenAI key only."
  }
  assert {
    condition     = toset(data.aws_iam_policy_document.execution_secrets["api"].statement[0].actions) == toset(["secretsmanager:GetSecretValue"])
    error_message = "Execution roles may only read secret values."
  }
}

run "task_roles_are_least_privilege" {
  command = apply

  assert {
    condition     = !contains(flatten([for s in data.aws_iam_policy_document.api.statement : s.actions]), "sqs:ReceiveMessage")
    error_message = "The api never consumes the ingest queue."
  }
  assert {
    condition     = !contains(flatten([for s in data.aws_iam_policy_document.api.statement : s.actions]), "ssm:PutParameter")
    error_message = "Only the worker may flip the index pointer."
  }
  assert {
    condition     = !contains(flatten([for s in data.aws_iam_policy_document.worker.statement : s.actions]), "events:PutEvents")
    error_message = "The worker publishes no audit events."
  }
  assert {
    condition = alltrue([
      for s in concat(data.aws_iam_policy_document.api.statement, data.aws_iam_policy_document.worker.statement) :
      !contains(s.resources, "*")
    ])
    error_message = "No task-role statement may use Resource \"*\"."
  }
  assert {
    condition     = toset([for s in data.aws_iam_policy_document.worker.statement : s.resources if s.sid == "WriteIndexSnapshots"][0]) == toset(["arn:aws:s3:::ai-support-test-index/index/*"])
    error_message = "The worker may write snapshots under index/ only."
  }
  assert {
    condition     = keys(aws_iam_role.task) == ["api", "worker"]
    error_message = "Only api and worker have task roles."
  }
}

run "alb_routes_v1_to_the_api_and_everything_else_to_the_ui" {
  command = apply

  assert {
    condition     = flatten([for c in aws_lb_listener_rule.api[0].condition : [for p in c.path_pattern : tolist(p.values)]]) == ["/v1/*"] && aws_lb_listener_rule.api[0].action[0].target_group_arn == aws_lb_target_group.this["api"].arn
    error_message = "/v1/* must go to the api target group."
  }
  assert {
    condition     = aws_lb_listener.http.default_action[0].target_group_arn == aws_lb_target_group.this["ui"].arn
    error_message = "Everything else goes to the ui."
  }
  assert {
    condition     = aws_lb_target_group.this["api"].health_check[0].path == "/v1/health" && aws_lb_target_group.this["ui"].health_check[0].path == "/_stcore/health"
    error_message = "Health checks: api /v1/health, ui /_stcore/health."
  }
  assert {
    condition     = aws_lb_target_group.this["ui"].stickiness[0].enabled && length(aws_lb_target_group.this["api"].stickiness) == 0
    error_message = "Only the ui (Streamlit websocket session) is sticky."
  }
  assert {
    condition     = aws_lb.this.idle_timeout > var.chat_timeout_s && aws_lb.this.drop_invalid_header_fields
    error_message = "The ALB must outlast a chat turn and drop invalid headers."
  }
}

run "deployments_roll_back_and_ui_reaches_api_through_service_connect" {
  command = apply

  assert {
    condition     = alltrue([for s in aws_ecs_service.this : s.deployment_circuit_breaker[0].enable && s.deployment_circuit_breaker[0].rollback])
    error_message = "A deployment that never gets healthy must roll back on its own."
  }
  assert {
    condition     = alltrue([for s in aws_ecs_service.this : s.enable_execute_command == false])
    error_message = "ECS Exec is off by default."
  }
  assert {
    condition     = aws_ecs_service.this["api"].service_connect_configuration[0].service[0].client_alias[0].dns_name == "api" && aws_ecs_service.this["api"].service_connect_configuration[0].service[0].client_alias[0].port == 8000
    error_message = "The api is reachable as http://api:8000 through Service Connect."
  }
  assert {
    condition     = aws_ecs_service.this["api"].service_connect_configuration[0].service[0].timeout[0].per_request_timeout_seconds > var.chat_timeout_s
    error_message = "Service Connect must not cut off a chat turn."
  }
  assert {
    condition     = aws_ecs_service.this["ui"].service_connect_configuration[0].enabled && length(aws_ecs_service.this["ui"].service_connect_configuration[0].service) == 0
    error_message = "The ui is a Service Connect client only."
  }
  assert {
    condition     = length(aws_ecs_service.this["worker"].service_connect_configuration) == 0 && length(aws_ecs_service.this["worker"].load_balancer) == 0
    error_message = "The worker has no load balancer and no Service Connect."
  }
}

run "a_secret_in_the_plain_environment_is_rejected" {
  command = plan

  variables {
    environment = {
      api    = { OPENAI_API_KEY = "sk-oops" }
      ui     = {}
      worker = {}
    }
  }

  expect_failures = [var.environment]
}

run "latest_tag_is_rejected" {
  command = plan

  variables {
    image = "111122223333.dkr.ecr.eu-central-1.amazonaws.com/ai-support-test:latest"
  }

  expect_failures = [var.image]
}

run "scaling_out_before_state_is_shared_is_rejected" {
  command = plan

  variables {
    desired_count = 2
  }

  expect_failures = [var.desired_count]
}

run "https_enforces_origin_verify_and_rejects_direct_requests" {
  command = apply

  variables {
    enable_https         = true
    alb_certificate_arn  = "arn:aws:acm:eu-central-1:111122223333:certificate/11111111-2222-3333-4444-555555555555"
    origin_verify_secret = "test-origin-verify-secret-012345"
  }

  assert {
    condition     = aws_lb_listener.https[0].port == 443 && aws_lb_listener.https[0].default_action[0].fixed_response[0].status_code == "403"
    error_message = "HTTPS default action must return 403 when X-Origin-Verify is missing."
  }
  assert {
    condition     = aws_lb_listener.http.default_action[0].fixed_response[0].status_code == "403" && length(aws_lb_listener_rule.api) == 0
    error_message = "HTTP listener must not forward directly when HTTPS edge mode is enabled."
  }
  assert {
    condition     = contains([for c in aws_lb_listener_rule.https_api[0].condition : try(c.http_header[0].http_header_name, "")], "X-Origin-Verify")
    error_message = "HTTPS API rule must require X-Origin-Verify."
  }
}

run "blue_green_configures_alternate_target_groups_and_bake_time" {
  command = apply

  variables {
    blue_green_enabled      = true
    blue_green_bake_minutes = 10
  }

  assert {
    condition     = aws_ecs_service.this["api"].deployment_configuration[0].strategy == "BLUE_GREEN"
    error_message = "api service must use ECS native BLUE_GREEN strategy."
  }
  assert {
    condition     = aws_ecs_service.this["ui"].deployment_configuration[0].strategy == "BLUE_GREEN"
    error_message = "ui service must use ECS native BLUE_GREEN strategy."
  }
  assert {
    condition     = length(aws_ecs_service.this["worker"].deployment_configuration) == 0 && aws_ecs_service.this["worker"].deployment_circuit_breaker[0].rollback
    error_message = "worker service has no ALB and keeps rolling circuit-breaker deployment."
  }
  assert {
    condition     = one(aws_ecs_service.this["api"].load_balancer).advanced_configuration[0].alternate_target_group_arn == aws_lb_target_group.green["api"].arn
    error_message = "api load_balancer must point alternate_target_group_arn at the green target group."
  }
}

run "blue_green_plans_configured_bake_time" {
  command = plan

  variables {
    blue_green_enabled      = true
    blue_green_bake_minutes = 10
  }

  assert {
    condition     = aws_ecs_service.this["api"].deployment_configuration[0].bake_time_in_minutes == "10"
    error_message = "Planned bake_time_in_minutes must match blue_green_bake_minutes."
  }
}
