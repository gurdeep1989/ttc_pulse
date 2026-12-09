# Terraform stacks

All AWS infrastructure is code. Region: **us-east-2**. Every resource is tagged
`project=ttc-pulse` and `stack=<name>`. Log in first with `aws login`; the
Makefile hands that short-lived session to Terraform (no stored keys).

Every change follows **plan → review → apply**: `make <stack>-plan` saves the
exact list of changes to `tfplan`; `make <stack>-apply` applies only that list.

## 1. `bootstrap/` — run once

Creates the S3 bucket that stores Terraform's state for the other stacks
(`ttc-pulse-tfstate-<account-id>`, versioned). Its own state is **local**, in
`infra/terraform/bootstrap/terraform.tfstate` — keep that file (it is gitignored,
not committed). If it is lost, the bucket still exists; re-import it with
`terraform import` rather than re-creating it.

```bash
make bootstrap-init && make bootstrap-plan && make bootstrap-apply
```

## 2. `foundation/` — always-on storage

Snapshot and lake buckets, Glue databases, Athena workgroups. State lives in the
bootstrap bucket (S3 backend with native locking). The bucket name contains the
account ID, so it is passed at init time and never committed.

```bash
make foundation-init && make foundation-plan && make foundation-apply
```

## Tests

`make tf-test` runs `terraform test` against a mock AWS provider — no AWS calls,
no cost. `make tf-lint` checks formatting and validates each stack.
