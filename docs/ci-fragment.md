# CI fragment for an atlas (GitLab)

A GitLab pipeline cannot `include:` a file from another instance, so this fragment is documented here for copy into the `.gitlab-ci.yml` of an atlas. It runs the engine on merge requests and on the default branch, publishes the exports to an S3 bucket through GitLab OIDC, triggers the consumers, and keeps the weekly stale job. The CI never reads the infrastructure: collectors run on an admin's workstation (ADR 0007).

Replace every `<...>` placeholder. Pin the engine by tag: a new tag is adopted in a merge request of the atlas, after the atlas's own secret scan has run on that engine snapshot (ADR 0001, decision 9).

## Variables

| Variable | Meaning | Protected |
|---|---|---|
| `OKF_ATLAS_REF` | Engine tag to install, for example `v1.0.0` | no |
| `ATLAS_EXPORT_BUCKET` | Bucket of the exports | no |
| `ATLAS_AWS_REGION` | Region of the bucket and of the STS calls | no |
| `ATLAS_AWS_ROLE_ARN` | Write role, `arn:aws:iam::<account-id>:role/<atlas-write-role>` | yes |
| `ATLAS_OIDC_AUDIENCE` | `aud` of the GitLab ID token; must match the role's trust | no |
| `ATLAS_AWS_CLI_IMAGE` | Image with the AWS CLI | no |
| `ATLAS_CONSUMER_PRIVATE_PROJECT`, `ATLAS_CONSUMER_PUBLIC_PROJECT` | Consumer projects to trigger, `<group>/<project>`; unset = no trigger | no |
| `ATLAS_STALE_TOKEN` | Project access token of the stale job; unset = dry run | yes, masked |

The publish and trigger jobs exist only when the five publish variables are set.

## Fragment

```yaml
stages: [validate, build, publish, notify]

workflow:
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
    - if: '$CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
    - if: '$CI_PIPELINE_SOURCE == "schedule" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'

default:
  image: python:3.12-slim
  before_script:
    - apt-get update -qq && apt-get install -y -qq git > /dev/null
    - pip install --quiet "git+https://github.com/rubijn/okf-atlas@${OKF_ATLAS_REF}"

.not-on-schedule: &not_on_schedule
  - if: '$CI_PIPELINE_SOURCE == "schedule"'
    when: never
  - when: on_success

validate:
  stage: validate
  rules: *not_on_schedule
  script:
    - atlas validate
    - atlas index --check
    - atlas scan

stale:
  stage: validate
  rules:
    - if: '$CI_PIPELINE_SOURCE == "schedule"'
  script:
    - atlas stale --summary stale-summary.json   # a dry run without ATLAS_STALE_TOKEN
  artifacts:
    paths: [stale-summary.json]

build-exports:
  stage: build
  rules:
    - if: '$CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
      changes: [atlas/**/*, schemas/**/*]
  script:
    - export TZ=UTC
    - version="$(atlas next-version --counter "$CI_PIPELINE_IID")"
    - atlas exports --version "$version" --out exports
    - atlas value-guard exports/public
    - echo "ATLAS_BUILD_VERSION=$version" > version.env
  artifacts:
    expire_in: 1 day
    paths: [exports/]
    reports:
      dotenv: version.env

publish-exports:
  stage: publish
  image: { name: $ATLAS_AWS_CLI_IMAGE, entrypoint: [""] }
  before_script: []
  needs: [{ job: build-exports, artifacts: true }]
  rules:
    - if: '$CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH && $ATLAS_EXPORT_BUCKET && $ATLAS_AWS_REGION && $ATLAS_AWS_ROLE_ARN && $ATLAS_OIDC_AUDIENCE && $ATLAS_AWS_CLI_IMAGE'
      changes: [atlas/**/*, schemas/**/*]
  resource_group: atlas-export-publish
  id_tokens:
    ATLAS_OIDC_TOKEN: { aud: $ATLAS_OIDC_AUDIENCE }
  script:
    - |
      set -eu
      v="$ATLAS_BUILD_VERSION"
      export AWS_DEFAULT_REGION="$ATLAS_AWS_REGION" AWS_PAGER=""
      set -- $(aws sts assume-role-with-web-identity --role-arn "$ATLAS_AWS_ROLE_ARN" \
        --role-session-name "atlas-publish-$CI_PIPELINE_ID" --web-identity-token "$ATLAS_OIDC_TOKEN" \
        --duration-seconds 900 --output text \
        --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]')
      export AWS_ACCESS_KEY_ID="$1" AWS_SECRET_ACCESS_KEY="$2" AWS_SESSION_TOKEN="$3"
      for e in private public; do
        # A version is immutable: --if-none-match refuses to overwrite it.
        aws s3api put-object --bucket "$ATLAS_EXPORT_BUCKET" --key "$e/$v/atlas-$e.tar.gz" \
          --body "exports/$e/$v/atlas-$e.tar.gz" --if-none-match '*' > /dev/null
        aws s3api put-object --bucket "$ATLAS_EXPORT_BUCKET" --key "$e/$v/export.json" \
          --body "exports/$e/$v/export.json" --if-none-match '*' > /dev/null
        aws s3api put-object --bucket "$ATLAS_EXPORT_BUCKET" --key "$e/latest.json" \
          --body "exports/$e/latest.json" --cache-control no-cache > /dev/null
      done
      echo "ATLAS_PUBLISHED_VERSION=$v" > published.env
  artifacts:
    reports:
      dotenv: published.env

.trigger: &trigger
  stage: notify
  needs: [{ job: publish-exports, artifacts: true }]
  allow_failure: true          # a consumer never blocks the atlas

trigger-private-consumer:
  <<: *trigger
  rules:
    - if: '$ATLAS_CONSUMER_PRIVATE_PROJECT && $CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
      changes: [atlas/**/*, schemas/**/*]
  variables:
    ATLAS_EXPORT_VERSION: $ATLAS_PUBLISHED_VERSION
    ATLAS_EXPORT_PREFIX: private
    ATLAS_EXPORT_SOURCE_URL: $CI_PIPELINE_URL
  trigger:
    project: $ATLAS_CONSUMER_PRIVATE_PROJECT

trigger-public-consumer:
  <<: *trigger
  rules:
    - if: '$ATLAS_CONSUMER_PUBLIC_PROJECT && $CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
      changes: [atlas/**/*, schemas/**/*]
  variables:
    ATLAS_EXPORT_VERSION: $ATLAS_PUBLISHED_VERSION
    ATLAS_EXPORT_PREFIX: public
    ATLAS_EXPORT_SOURCE_URL: $CI_PIPELINE_URL
  trigger:
    project: $ATLAS_CONSUMER_PUBLIC_PROJECT
```

## AWS side (ADR 0006)

- One bucket, versioning on, Block Public Access on, two prefixes `private/` and `public/`. No lifecycle rule: every version is kept.
- **Write role**, trusted by the atlas project through the GitLab OIDC provider (`aud` = `ATLAS_OIDC_AUDIENCE`, `sub` = `project_path:<group>/<atlas-project>:ref_type:branch:ref:<default-branch>`): `s3:PutObject` on `<bucket>/private/*` and `<bucket>/public/*`, nothing else.
- **One read role per consumer**: `s3:GetObject` on its own prefix only. A consumer of the public export has no right on `private/`.
