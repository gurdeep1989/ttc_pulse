output "state_bucket" {
  description = "Bucket for the other stacks' Terraform state (passed to foundation at init)."
  value       = aws_s3_bucket.state.bucket
}
