---
type: deployment
title: Example API production
description: Fictional production deployment of the example API.
status: stable
lifecycle: active
owner: example-platform-team
on_call: true
of: service/example-api
environment: prod
runtime: ecs-fargate
deployed_by: "example-api pipeline"
account: cloud-account/example-prod
region: eu-west-3
cluster: example-cluster
namespace: api
release: example-api
secret_refs:
  - example-api-db-credentials
verified:
  - by: "process:collect-aws"
    at: 2026-11-13T10:00:00+01:00
sources:
  - id: aws-ecs
    resource: "aws:example-prod/eu-west-3:ecs:DescribeServices"
stale_after: 2027-02-11T10:00:00+01:00
generated:
  by: "process:collect-aws"
  at: 2026-11-13T10:00:00+01:00
---

# Layout

- One service in cluster `example-cluster`, deployed in [Example Production](/cloud-account/example-prod.md).[^aws-ecs]

# Restart

- Redeploy through the example-api pipeline.[^aws-ecs]

[^aws-ecs]: ECS services of the example production account.
