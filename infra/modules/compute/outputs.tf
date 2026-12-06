output "cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "service_names" {
  description = "aws ecs wait services-stable --cluster <cluster> --services <these>"
  value       = [for s in aws_ecs_service.this : s.name]
}

output "alb_dns_name" {
  description = "http://<this>/v1/health (HTTP until step 16)."
  value       = aws_lb.this.dns_name
}

output "alb_arn" {
  value = aws_lb.this.arn
}

output "alb_zone_id" {
  description = "For the Route 53 alias in step 16."
  value       = aws_lb.this.zone_id
}

output "task_role_arns" {
  value = { for k, r in aws_iam_role.task : k => r.arn }
}

output "execution_role_arns" {
  value = { for k, r in aws_iam_role.execution : k => r.arn }
}

output "log_group_names" {
  value = { for k, g in aws_cloudwatch_log_group.this : k => g.name }
}

output "task_definitions" {
  description = "Rendered task definitions (tests and debugging; contain no secret values)."
  value       = aws_ecs_task_definition.this
}

output "alb_arn_suffix" {
  value = aws_lb.this.arn_suffix
}

output "target_group_arn_suffixes" {
  value = { for k, tg in aws_lb_target_group.this : k => tg.arn_suffix }
}
