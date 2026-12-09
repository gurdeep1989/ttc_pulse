output "snapshots_bucket" {
  description = "Raw TTC snapshot bundles (collector writes here, Phase 7)."
  value       = aws_s3_bucket.snapshots.bucket
}

output "lake_bucket" {
  description = "Iceberg warehouse files and Athena results."
  value       = aws_s3_bucket.lake.bucket
}
