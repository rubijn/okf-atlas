# ADR 0006: Export distribution and consumer contract

- Status: Accepted
- Date: 2026-11-12

## Context

Deliverables for human readers live in separate consumer repositories (ADR 0001): a catalogue site built from the public export, an on-call guide built from the private export, and others to come. Each must stay up to date with the atlas.

The failure mode is known: a document that cites another one by path, with no check, keeps stating facts after they changed at the source, and nobody is told.

This ADR states the decisions. The details are in two documents of the engine, which consumers code against:

- [`okf_atlas/schemas/export-format.md`](../../okf_atlas/schemas/export-format.md): files, archive layout, records, catalogue, `content_hash`, format versioning;
- [`okf_atlas/schemas/consumer-contract.md`](../../okf_atlas/schemas/consumer-contract.md): fetching, `atlas.lock`, citation syntax, drift check, pipeline integration.

## Decision

1. **Versioned exports.** Each merge to the default branch of the atlas repository that changes `atlas/` or `schemas/` produces a new export version. Version format: `YYYY.MM.DD.N` (for `N`, see the amendment of 2026-11-13).
2. **Channel: an S3 bucket** with two prefixes and separate IAM policies:

   ```text
   s3://<bucket>/private/<version>/atlas-private.tar.gz
   s3://<bucket>/private/<version>/export.json
   s3://<bucket>/private/latest.json
   s3://<bucket>/public/<version>/atlas-public.tar.gz
   s3://<bucket>/public/<version>/export.json
   s3://<bucket>/public/latest.json
   ```

   - `<version>/export.json` is the immutable descriptor of a version (checksum, size, counts); `latest.json` is a byte copy of the newest descriptor and the only object that is overwritten.
   - The atlas pipeline assumes a role through the forge's OIDC provider that can only write to this bucket. It has no other cloud permission.
   - Each consumer pipeline assumes a read-only role limited to the prefix it is entitled to: `private/` for a consumer of the private export, `public/` for a consumer of the public export.
   - Bucket versioning is on; exported versions are immutable.
3. **Export content.** The format is `okf-atlas-export` 2.x (amendment of 2026-12-08).
   - Private: the `atlas/` bundle, `index/`, one JSON file per type, a catalogue and a manifest.
   - Public: one JSON file per type with publishable fields only (ADR 0005), a catalogue and a manifest.
   - Every exported entity carries its ID, its aliases and a `content_hash` computed over its exported fields (and, in the private export, its body).
   - The manifest, the version descriptor and `latest.json` carry the key `atlas`: the name of the atlas that built the export.
4. **Trigger.** After publishing, the atlas pipeline triggers the consumer pipelines (GitLab multi-project trigger), passing the new version.
5. **Consumer contract** (version 2, amendment of 2026-12-08).
   - The consumer downloads the export into a generated folder. Generated content is never edited by hand.
   - The consumer pins the atlas and the version it built against in `atlas.lock`.
   - Hand-written text cites entities by ID, written `<atlas>:<id>`, where `<atlas>` is the name of the atlas (for example `example-atlas:deployment/example-tracker-prod`). A bare `atlas:` prefix is malformed.
   - A **drift check** in the consumer pipeline compares, for each cited ID, the `content_hash` recorded when the text was last reviewed with the hash in the new export. It reports text whose cited entity changed, was decommissioned or disappeared. A missing ID fails the pipeline; a changed entity opens a review item.
   - An ID found only in `aliases` is reported with its new ID.

## Rejected options

- **A Git submodule of the atlas in each consumer.** It gives every consumer the private source, bodies included, and pins by commit without any drift signal.
- **Consumers reading the atlas repository directly.** A consumer of the public export would need access to private data.
- **Release assets of the forge.** The public and the private archives would share the same read permission.

## Consequences

- The atlas pipeline is no longer strictly without infrastructure access: it holds one write-only role on one bucket. It still cannot read any infrastructure (ADR 0007).
- A bucket, its IAM policies and the OIDC trust of the atlas project and of each consumer project must exist. They are themselves atlas entities.
- A consumer pipeline that is red on drift blocks its own delivery, not the atlas.
- An entity edit can trigger review work in several consumer repositories. The hash is computed on exported fields only, so a private-only change does not disturb a consumer of the public export.

## Amendments

### 2026-11-13 — The version counter is the pipeline number

Rule 1 gives the version format `YYYY.MM.DD.N`, and rule 2 a pipeline role that can only write to the bucket. A counter that restarts each day would need to read the previous version from the bucket. `N` is therefore the pipeline IID of the forge: versions stay unique and sortable by date then `N`; `N` does not restart at 1 and has gaps; the role needs `s3:PutObject` only. Immutability is kept by a conditional write that refuses an existing key.

### 2026-11-13 — Consumers are triggered natively, without tokens

Rule 4 uses GitLab's native `trigger:` keyword. No trigger token is created or stored. The person whose push starts the atlas pipeline must be at least Developer on each consumer project; the downstream pipeline runs as that person.

### 2026-11-13 — Every export version is kept

No export version is deleted. A consumer pinned to an old version in its `atlas.lock` can always fetch it again. The archives are small; the rule is revisited if the bucket size becomes a concern. Bucket versioning (rule 2) is not retention: it only protects overwritten or deleted objects.

### 2026-11-14 — Read roles trust every ref of the consumer project

The consumer contract runs the drift check on merge requests and tags, not only on the default branch. The read role of a consumer is therefore trusted for every ref of that consumer's project, provided every member of that project may read the export it is entitled to: a job on any branch then reads nothing its author is not entitled to. The role stays read-only on its prefix. The write role of the atlas stays bound to the protected default branch.

### 2026-11-14 — The bucket and the roles are infrastructure as code

The bucket, the write role and the read roles are declared as infrastructure as code (Terraform) in the atlas repository, in an account chosen by the maintainers (`<account>`); nothing is created by hand. An existing OIDC provider for the forge in that account is looked up, not managed. A maintainer applies the code from a workstation: the pipeline never runs Terraform and has no right on the infrastructure beyond the roles created there (ADR 0007). The account ID and the location of the Terraform state stay in git-ignored files. IAM sees only the `aud` and `sub` claims of a GitLab ID token, so the write role is bound to the default branch through `sub`; that the branch is protected is enforced in the forge.

### 2026-12-08 — Citation prefix per atlas and export format 2.0 (ADR 0011)

Rule 5 first wrote citations as `atlas:<id>`, which cannot tell two atlases apart. A citation is now `<atlas>:<id>`, the name of the atlas (`name` in `atlas.json`, equal to its `citation_prefix`) as prefix, and a bare `atlas:` is refused. Rule 3: the export format is `okf-atlas-export` 2.0, and the manifest, the version descriptor and `latest.json` carry the key `atlas`. The consumer contract becomes version 2, and the lock gains the key `atlas`. A consumer of version 1 moves by rewriting its citations, then re-baselining its lock on a 2.x export.
