# Application Load Balancer: one public entry point, routing by path.
#   /v1/*   -> api target group (health: /v1/health)
#   default -> ui  target group (health: /_stcore/health, sticky: Streamlit keeps one
#              websocket session per browser in ONE task's memory)
# HTTP only until step 16 (CloudFront + ACM in front; the ALB then accepts CloudFront only).

resource "aws_lb" "this" {
  name                       = var.name_prefix
  load_balancer_type         = "application"
  internal                   = false
  security_groups            = [var.alb_security_group_id]
  subnets                    = var.subnet_ids
  drop_invalid_header_fields = true # request smuggling protection
  enable_deletion_protection = var.alb_deletion_protection
  # A chat turn can take chat_timeout_s; the default 60 s would cut it off with a 504.
  idle_timeout = local.proxy_timeout_s
}

resource "aws_lb_target_group" "this" {
  for_each = local.ports

  name                 = "${var.name_prefix}-${each.key}"
  port                 = each.value
  protocol             = "HTTP"
  target_type          = "ip" # awsvpc tasks register by IP
  vpc_id               = var.vpc_id
  deregistration_delay = 30 # default 300 s makes every deploy wait 5 minutes

  health_check {
    path                = local.health_paths[each.key]
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }

  dynamic "stickiness" {
    for_each = each.key == "ui" ? [1] : []
    content {
      type            = "lb_cookie"
      cookie_duration = 86400
      enabled         = true
    }
  }

  lifecycle {
    create_before_destroy = true # a changed target group never leaves the listener empty
  }
}

locals {
  health_paths = {
    api = "/v1/health"
    ui  = "/_stcore/health"
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP"

  # Step 15 (no cert): forward to UI. Step 16 (HTTPS active): reject direct HTTP requests.
  dynamic "default_action" {
    for_each = var.enable_https ? [] : [1]
    content {
      type             = "forward"
      target_group_arn = aws_lb_target_group.this["ui"].arn
    }
  }

  dynamic "default_action" {
    for_each = var.enable_https ? [1] : []
    content {
      type = "fixed-response"
      fixed_response {
        content_type = "text/plain"
        message_body = "Forbidden"
        status_code  = "403"
      }
    }
  }
}

resource "aws_lb_listener_rule" "api" {
  count = var.enable_https ? 0 : 1

  listener_arn = aws_lb_listener.http.arn
  priority     = 10

  condition {
    path_pattern {
      values = ["/v1/*"]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["api"].arn
  }
}

# --- Step 16: HTTPS listener + X-Origin-Verify header enforcement --------------------------
resource "aws_lb_listener" "https" {
  count = var.enable_https ? 1 : 0

  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.alb_certificate_arn

  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "Forbidden: direct ALB access is disabled"
      status_code  = "403"
    }
  }

  lifecycle {
    precondition {
      condition     = var.alb_certificate_arn != null && var.origin_verify_secret != null && length(var.origin_verify_secret) >= 16
      error_message = "alb_certificate_arn and origin_verify_secret (>= 16 chars) are required when enable_https is true."
    }
  }
}

resource "aws_lb_listener_rule" "https_api" {
  count = var.enable_https ? 1 : 0

  listener_arn = aws_lb_listener.https[0].arn
  priority     = 10

  condition {
    path_pattern {
      values = ["/v1/*"]
    }
  }

  condition {
    http_header {
      http_header_name = "X-Origin-Verify"
      values           = [var.origin_verify_secret]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["api"].arn
  }
}

resource "aws_lb_listener_rule" "https_ui" {
  count = var.enable_https ? 1 : 0

  listener_arn = aws_lb_listener.https[0].arn
  priority     = 20

  condition {
    http_header {
      http_header_name = "X-Origin-Verify"
      values           = [var.origin_verify_secret]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["ui"].arn
  }
}

# --- Step 17: ECS native Blue/Green alternate target groups & test listener ----------------
resource "aws_lb_target_group" "green" {
  for_each = var.blue_green_enabled ? local.ports : {}

  name                 = substr("${var.name_prefix}-${each.key}-g", 0, 32)
  port                 = each.value
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = var.vpc_id
  deregistration_delay = 30

  health_check {
    path                = local.health_paths[each.key]
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }

  dynamic "stickiness" {
    for_each = each.key == "ui" ? [1] : []
    content {
      type            = "lb_cookie"
      cookie_duration = 86400
      enabled         = true
    }
  }

  lifecycle {
    create_before_destroy = true
  }
}

# Explicit UI rule on HTTP :80 when blue/green is enabled without HTTPS (production_listener_rule needs a rule ARN).
resource "aws_lb_listener_rule" "http_ui" {
  count = var.blue_green_enabled && !var.enable_https ? 1 : 0

  listener_arn = aws_lb_listener.http.arn
  priority     = 20

  condition {
    path_pattern {
      values = ["/*"]
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["ui"].arn
  }
}

resource "aws_lb_listener" "test" {
  count = var.blue_green_enabled ? 1 : 0

  load_balancer_arn = aws_lb.this.arn
  port              = var.enable_https ? 8443 : 8080
  protocol          = var.enable_https ? "HTTPS" : "HTTP"
  ssl_policy        = var.enable_https ? "ELBSecurityPolicy-TLS13-1-2-2021-06" : null
  certificate_arn   = var.alb_certificate_arn

  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "Forbidden"
      status_code  = "403"
    }
  }
}

resource "aws_lb_listener_rule" "test_api" {
  count = var.blue_green_enabled ? 1 : 0

  listener_arn = aws_lb_listener.test[0].arn
  priority     = 10

  condition {
    path_pattern {
      values = ["/v1/*"]
    }
  }

  dynamic "condition" {
    for_each = var.enable_https ? [1] : []
    content {
      http_header {
        http_header_name = "X-Origin-Verify"
        values           = [var.origin_verify_secret]
      }
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.green["api"].arn
  }
}

resource "aws_lb_listener_rule" "test_ui" {
  count = var.blue_green_enabled ? 1 : 0

  listener_arn = aws_lb_listener.test[0].arn
  priority     = 20

  condition {
    path_pattern {
      values = ["/*"]
    }
  }

  dynamic "condition" {
    for_each = var.enable_https ? [1] : []
    content {
      http_header {
        http_header_name = "X-Origin-Verify"
        values           = [var.origin_verify_secret]
      }
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.green["ui"].arn
  }
}

locals {
  production_listener_rules = var.blue_green_enabled ? (
    var.enable_https
    ? { api = aws_lb_listener_rule.https_api[0].arn, ui = aws_lb_listener_rule.https_ui[0].arn }
    : { api = aws_lb_listener_rule.api[0].arn, ui = aws_lb_listener_rule.http_ui[0].arn }
  ) : {}
  test_listener_rules = var.blue_green_enabled ? {
    api = aws_lb_listener_rule.test_api[0].arn
    ui  = aws_lb_listener_rule.test_ui[0].arn
  } : {}
}
