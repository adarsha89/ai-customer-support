# Step 16 DNS + regional ACM certificates.
# Shared between envs/local (Route 53 + ACM on LocalStack Hobby) and envs/aws (origin cert,
# Route 53 hosted zone, CloudFront alias A/AAAA records).

resource "aws_route53_zone" "this" {
  count = var.create_zone ? 1 : 0

  name = var.zone_name
}

data "aws_route53_zone" "existing" {
  count = var.create_zone ? 0 : 1

  name         = var.zone_name
  private_zone = false
}

locals {
  zone_id      = var.create_zone ? aws_route53_zone.this[0].zone_id : data.aws_route53_zone.existing[0].zone_id
  name_servers = var.create_zone ? aws_route53_zone.this[0].name_servers : data.aws_route53_zone.existing[0].name_servers
}

# Regional ACM certificates (e.g. origin.<domain> for the ALB in var.region).
# CloudFront viewer certs must live in us-east-1 and are created by modules/edge.
resource "aws_acm_certificate" "this" {
  for_each = toset(var.cert_domains)

  domain_name       = each.value
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "cert_validation" {
  for_each = toset(var.cert_domains)

  zone_id         = local.zone_id
  name            = tolist(aws_acm_certificate.this[each.key].domain_validation_options)[0].resource_record_name
  type            = tolist(aws_acm_certificate.this[each.key].domain_validation_options)[0].resource_record_type
  ttl             = 60
  records         = [tolist(aws_acm_certificate.this[each.key].domain_validation_options)[0].resource_record_value]
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "this" {
  for_each = var.wait_for_validation ? aws_acm_certificate.this : {}

  certificate_arn         = each.value.arn
  validation_record_fqdns = [aws_route53_record.cert_validation[each.key].fqdn]
}

# Alias A + AAAA records (CloudFront distribution or ALB).
resource "aws_route53_record" "alias_a" {
  for_each = var.alias_records

  zone_id = local.zone_id
  name    = each.key
  type    = "A"

  alias {
    name                   = each.value.dns_name
    zone_id                = each.value.zone_id
    evaluate_target_health = each.value.evaluate_target_health
  }
}

resource "aws_route53_record" "alias_aaaa" {
  for_each = var.alias_records

  zone_id = local.zone_id
  name    = each.key
  type    = "AAAA"

  alias {
    name                   = each.value.dns_name
    zone_id                = each.value.zone_id
    evaluate_target_health = each.value.evaluate_target_health
  }
}

# Plain A records (used by envs/local to verify LocalStack DNS resolution with dig).
resource "aws_route53_record" "a" {
  for_each = var.a_records

  zone_id = local.zone_id
  name    = each.key
  type    = "A"
  ttl     = 60
  records = each.value
}
