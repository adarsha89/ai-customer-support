# Remote state in S3 with S3-native locking (use_lockfile; the DynamoDB lock table is
# deprecated). The bucket comes from infra/bootstrap. Partial configuration: the bucket name
# is passed at init time so it isn't hard-coded here:
#   terraform init -backend-config=backend.hcl     (copy backend.hcl.example)
terraform {
  backend "s3" {
    key          = "ai-support/aws/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}
