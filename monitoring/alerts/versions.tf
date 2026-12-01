terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

# Local state on purpose: this root module only exists while the endpoint is
# live. terraform.tfstate is written here and is excluded by .gitignore.
provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "northstar"
      Environment = "dev"
      ManagedBy   = "terraform"
      Lab         = "6"
    }
  }
}
