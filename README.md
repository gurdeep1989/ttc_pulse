# TTC Pulse

Live Toronto transit (TTC) on-time performance: GTFS-Realtime feed → Kafka → Iceberg on S3 → dbt → plain-English AI questions, running on Kubernetes (EKS) with one-button start/stop.

> Work in progress. Design spec: [`docs/superpowers/specs/2026-11-04-ttc-pulse-design.pdf`](docs/superpowers/specs/2026-11-04-ttc-pulse-design.pdf)

## Status

- [x] Repo layout (spec §17)
- [x] Week-1 feed check (spec §16, V1 + V6) — `scripts/feed_check/`, results in [`docs/week1-verifications.md`](docs/week1-verifications.md)
- [ ] Terraform bootstrap + foundation
- [ ] Collector Lambda live

## Data licence

Contains information licensed under the Open Government Licence – Toronto.
