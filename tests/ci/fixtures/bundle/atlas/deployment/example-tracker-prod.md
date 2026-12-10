---
type: deployment
title: Example Tracker production
description: Production deployment of Example Tracker on the example ground cluster.
status: draft
lifecycle: active
owner: example-platform-team
on_call: true
of: tool/example-tracker
environment: prod
runtime: eks
deployed_by: "Helm release from the example-tracker-config pipeline"
account: cloud-account/example-ground-prod
region: eu-west-1
cluster: example-ground-eks
namespace: tracker
release: example-tracker
url: "https://tracker.example.com"
endpoints:
  - "198.51.100.20:443"
  - "https://tracker-internal.example.net"
logs: "CloudWatch log group /example/tracker in account 123456789012"
secret_refs:
  - example-tracker-db-credentials
unconfirmed:
  - region
  - endpoints
verified:
  - by: "human:on-call"
    at: 2026-11-13T15:00:00+01:00
  - by: "process:collect-aws"
    at: 2026-10-01T10:00:00+02:00
sources:
  - id: aws-eks
    resource: "aws:example-ground-prod/eu-west-1:eks:DescribeCluster"
    title: EKS cluster of the example ground production account
stale_after: 2027-02-11T15:00:00+01:00
---

# Layout

- Runs as a Helm release in namespace `tracker` of `example-ground-eks`.[^aws-eks]

# Resources

- Internal load balancer at `192.0.2.15`, in account `123456789012`.[^aws-eks]

# Restart

- Redeploy through the `example-tracker-config` pipeline.[^aws-eks]

[^aws-eks]: EKS cluster of the example ground production account.
