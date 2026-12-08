---
type: alert
title: Example API error rate
description: Fictional alarm on the error rate of the example API in production.
status: stable
lifecycle: active
owner: example-platform-team
watches: deployment/example-api-prod
alert_source: cloudwatch
name_pattern: "example-api-5xx-*"
severity: major
has_action: false
channels: "example on-call channel"
verified:
  - by: "process:collect-aws"
    at: 2026-11-13T10:00:00+01:00
sources:
  - resource: "aws:example-prod/eu-west-3:cloudwatch:DescribeAlarms"
stale_after: 2027-02-11T10:00:00+01:00
generated:
  by: "process:collect-aws"
  at: 2026-11-13T10:00:00+01:00
---
