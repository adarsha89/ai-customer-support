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
  mock_resource "aws_s3_bucket" {
    defaults = {
      arn    = "arn:aws:s3:::ai-support-tfstate-111122223333"
      bucket = "ai-support-tfstate-111122223333"
    }
  }
  mock_resource "aws_kms_key" {
    defaults = {
      arn = "arn:aws:kms:eu-central-1:111122223333:key/11111111-2222-3333-4444-555555555555"
    }
  }
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = {
      arn = "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com"
    }
  }
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::111122223333:role/mock"
    }
  }
}

run "state_only_without_github_repo" {
  command = apply

  assert {
    condition     = length(aws_iam_openid_connect_provider.github) == 0 && output.github_deploy_role_arn == null
    error_message = "Without github_repo, bootstrap creates only the state bucket."
  }
}

run "oidc_trust_pins_repo_and_production_environment" {
  command = apply

  variables {
    github_repo = "octocat/ai-customer-support"
  }

  assert {
    condition     = aws_iam_openid_connect_provider.github[0].url == "https://token.actions.githubusercontent.com"
    error_message = "OIDC provider must point at GitHub Actions."
  }
  assert {
    condition     = contains(flatten([for s in data.aws_iam_policy_document.github_deploy_trust[0].statement : [for c in s.condition : c.values if c.variable == "token.actions.githubusercontent.com:sub"]]), "repo:octocat/ai-customer-support:environment:production")
    error_message = "Deploy role trust policy must pin sub to repo:<owner>/<repo>:environment:production."
  }
  assert {
    condition     = contains(flatten([for s in data.aws_iam_policy_document.github_plan_trust[0].statement : [for c in s.condition : c.values if c.variable == "token.actions.githubusercontent.com:sub"]]), "repo:octocat/ai-customer-support:pull_request")
    error_message = "Plan role trust policy must allow pull_request."
  }
}

run "rejects_invalid_github_repo" {
  command = plan

  variables {
    github_repo = "not-a-repo"
  }

  expect_failures = [var.github_repo]
}
