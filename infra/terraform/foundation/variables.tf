variable "region" {
  description = "AWS region for everything (Build Journal decision 2026-11-27)."
  type        = string
  default     = "us-east-2"
}

variable "snapshot_retention_days" {
  description = "Days to keep raw TTC snapshots before S3 deletes them (decision 2026-11-28)."
  type        = number
  default     = 90

  validation {
    condition     = var.snapshot_retention_days >= 30 && floor(var.snapshot_retention_days) == var.snapshot_retention_days
    error_message = "snapshot_retention_days must be a whole number of at least 30, so a typo cannot delete recent data."
  }
}

variable "alert_email" {
  description = "Where collector alarms are emailed. Private: set it in gitignored terraform.tfvars, never in code."
  type        = string
  # No default on purpose: the public repo must not contain the address.

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))
    error_message = "alert_email must look like an email address."
  }
}
