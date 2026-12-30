output "snapshots_bucket" {
  description = "Raw TTC snapshot bundles (collector writes here, Phase 7)."
  value       = aws_s3_bucket.snapshots.bucket
}

output "lake_bucket" {
  description = "Iceberg warehouse files and Athena results."
  value       = aws_s3_bucket.lake.bucket
}

output "glue_databases" {
  description = "Glue databases (warehouse layers + dev twins)."
  value       = sort(keys(aws_glue_catalog_database.this))
}

output "athena_workgroups" {
  description = "Athena workgroup -> query results location."
  value       = { for k, wg in aws_athena_workgroup.this : k => wg.configuration[0].result_configuration[0].output_location }
}

output "collector_function_name" {
  description = "The collector Lambda (runs every minute)."
  value       = aws_lambda_function.collector.function_name
}

output "timetable_function_name" {
  description = "The daily timetable (GTFS) capture Lambda (Phase 7b)."
  value       = aws_lambda_function.timetable.function_name
}
