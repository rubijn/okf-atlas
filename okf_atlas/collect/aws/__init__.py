"""AWS collector (ADR 0007): read-only calls through the `aws` CLI.

Covers `cloud-account` (Organizations account list and Identity Center
permission set names) and the refresh of the existing `alert` entities from
the CloudWatch alarms (`alarms.py`, amendment of 2026-11-15). Deployments are
declared in `fields.json` but not collected yet.
"""
