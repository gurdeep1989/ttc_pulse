# TTC Pulse shortcuts. Run `make <target>` from the repo root.
#
# Terraform flow for each stack:  init (once) -> plan (review the list) -> apply (does exactly that plan)
# Extra Terraform flags:          make foundation-plan ARGS=-destroy

SHELL  := /bin/bash
REGION := us-east-2
TF_DIR := infra/terraform
ARGS   ?=

# Hand the `aws login` session to Terraform as temporary environment credentials.
AWS_ENV = eval "$$(aws configure export-credentials --format env)"
ACCOUNT = $$(aws sts get-caller-identity --query Account --output text)

# Python: point straight at the project's source folders. macOS keeps marking the
# editable-install .pth files in .venv hidden, and Python 3.14 skips hidden .pth files.
PY     := .venv/bin/python
PYPATH := libs/ttc_schemas/src:services/collector/src

.PHONY: py-test feed-check aws-check tf-test tf-lint \
        bootstrap-init bootstrap-plan bootstrap-apply \
        foundation-init foundation-plan foundation-apply

## All Python tests (translator library + collector).
py-test:
	@for d in libs/ttc_schemas services/collector; do \
	  echo "== pytest: $$d"; \
	  (cd $$d && PYTHONPATH=src $(CURDIR)/$(PY) -m pytest -q) || exit 1; \
	done

## Live TTC feed check (spec §16, V1/V6). Extra flags: make feed-check ARGS=--no-save
feed-check:
	PYTHONPATH=$(PYPATH) $(PY) scripts/feed_check/feed_check.py $(ARGS)

## Fail fast with a clear message if the AWS session has expired.
aws-check:
	@acct=$$(aws sts get-caller-identity --query Account --output text 2>/dev/null) \
	  || { echo "AWS session expired or missing — run: aws login" >&2; exit 1; }; \
	echo "AWS OK: account $$acct, region $(REGION)"

## Offline tests against a mock AWS provider (no AWS calls, no cost, no login needed).
## They use their own working folder (.terraform-test) so they never touch the real backend.
tf-test:
	@for s in bootstrap foundation; do \
	  [ -d $(TF_DIR)/$$s/tests ] || continue; \
	  echo "== terraform test: $$s"; \
	  TF_DATA_DIR=.terraform-test terraform -chdir=$(TF_DIR)/$$s init -backend=false -input=false >/dev/null \
	    && TF_DATA_DIR=.terraform-test terraform -chdir=$(TF_DIR)/$$s test || exit 1; \
	done

## Formatting and syntax checks for every stack.
tf-lint:
	terraform fmt -check -recursive $(TF_DIR)
	@for s in bootstrap foundation; do \
	  [ -d $(TF_DIR)/$$s ] || continue; \
	  TF_DATA_DIR=.terraform-test terraform -chdir=$(TF_DIR)/$$s init -backend=false -input=false >/dev/null \
	    && TF_DATA_DIR=.terraform-test terraform -chdir=$(TF_DIR)/$$s validate || exit 1; \
	done

## bootstrap: the Terraform state bucket (local state, run once).
bootstrap-init: aws-check
	$(AWS_ENV) && terraform -chdir=$(TF_DIR)/bootstrap init -input=false

bootstrap-plan: aws-check
	$(AWS_ENV) && terraform -chdir=$(TF_DIR)/bootstrap plan -input=false -out=tfplan $(ARGS)

bootstrap-apply: aws-check
	$(AWS_ENV) && terraform -chdir=$(TF_DIR)/bootstrap apply -input=false tfplan

## foundation: buckets, Glue databases, Athena workgroups (state in the bootstrap bucket).
foundation-init: aws-check
	$(AWS_ENV) && terraform -chdir=$(TF_DIR)/foundation init -input=false -reconfigure \
	  -backend-config="bucket=ttc-pulse-tfstate-$(ACCOUNT)"

foundation-plan: aws-check
	$(AWS_ENV) && terraform -chdir=$(TF_DIR)/foundation plan -input=false -out=tfplan $(ARGS)

foundation-apply: aws-check
	$(AWS_ENV) && terraform -chdir=$(TF_DIR)/foundation apply -input=false tfplan
