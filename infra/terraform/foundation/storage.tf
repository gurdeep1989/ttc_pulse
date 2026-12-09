# Always-on storage (spec §3, §8.2): raw TTC snapshots and the Iceberg lake.

resource "aws_s3_bucket" "snapshots" {
  bucket = "ttc-pulse-snapshots-${local.account_id}"
  lifecycle {
    prevent_destroy = true # holds the only copy of raw history
  }
}

resource "aws_s3_bucket" "lake" {
  bucket = "ttc-pulse-lake-${local.account_id}"
  lifecycle {
    prevent_destroy = true # holds every Iceberg table
  }
}

locals {
  # Settings shared by both buckets. No versioning: snapshots are write-once and
  # Iceberg keeps its own table snapshots, so object versions would only add cost.
  buckets = {
    snapshots = aws_s3_bucket.snapshots.id
    lake      = aws_s3_bucket.lake.id
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each                = local.buckets
  bucket                  = each.value
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = local.buckets
  bucket   = each.value
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "snapshots" {
  bucket = aws_s3_bucket.snapshots.id

  rule {
    id     = "expire-raw-snapshots"
    status = "Enabled"
    filter {
      prefix = "ttc/snapshots/"
    }
    expiration {
      days = var.snapshot_retention_days
    }
  }

  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id

  # Only Athena's scratch results expire here. Table data is never deleted by a
  # lifecycle rule: Iceberg tracks its own files, and iceberg_maintenance owns retention.
  rule {
    id     = "expire-athena-results"
    status = "Enabled"
    filter {
      prefix = "athena-results/"
    }
    expiration {
      days = 7
    }
  }

  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}
