# Glue Data Catalog databases (spec §8.2): the warehouse's labelled sections.
# raw -> staging -> marts are the dbt layers; ops holds pipeline/AI metrics.
# dev_ twins are for local development against real S3/Athena (spec §8.5).
# ci_* databases are created and dropped by CI runs, not here.

locals {
  layers         = ["raw", "staging", "marts", "ops"]
  glue_databases = concat(local.layers, [for l in local.layers : "dev_${l}"])
}

resource "aws_glue_catalog_database" "this" {
  for_each     = toset(local.glue_databases)
  name         = each.key
  location_uri = "s3://${aws_s3_bucket.lake.bucket}/${each.key}/"
  description  = "TTC Pulse ${each.key} layer (Iceberg tables)"
}
