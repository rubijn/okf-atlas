---
type: cloud-account
title: Example Production
description: Fictional AWS account that hosts the example production workloads.
status: stable
lifecycle: active
owner: example-platform-team
provider: aws
account_id: "123456789012"
account_name: example-prod
environment: prod
regions:
  - eu-west-3
verified:
  - by: "process:collect-aws"
    at: 2026-11-13T10:00:00+01:00
sources:
  - resource: "aws:example-prod/eu-west-3:organizations:DescribeAccount"
stale_after: 2027-05-12T10:00:00+01:00
generated:
  by: "process:collect-aws"
  at: 2026-11-13T10:00:00+01:00
---
