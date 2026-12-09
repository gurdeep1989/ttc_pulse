provider "aws" {
  region = var.region
  default_tags {
    tags = {
      project = "ttc-pulse"
      stack   = "foundation"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
}
