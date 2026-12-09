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
