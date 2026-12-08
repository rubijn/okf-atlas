---
type: cloud-account
title: Example Ground Production
description: AWS account that hosts the example ground production workloads.
status: stable
lifecycle: active
owner: example-platform-team
on_call: true
provider: aws
account_id: "123456789012"
account_name: example-ground-prod
environment: prod
regions:
  - eu-west-1
verified:
  - by: "process:collect-aws"
    at: 2026-11-12T10:00:00+01:00
sources:
  - resource: "aws:example-ground-prod/eu-west-3:organizations:DescribeAccount"
stale_after: 2027-05-11T10:00:00+01:00
generated:
  by: "process:collect-aws"
  at: 2026-11-12T10:00:00+01:00
---
