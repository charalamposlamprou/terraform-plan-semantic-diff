# Terraform Plan Semantic Diff

See what a Terraform pull request will do to each environment before anyone runs `apply`. One PR comment counts what each environment creates, changes, replaces and destroys, leads with what needs a careful look, lists each change at field level, and keeps the Terraform-style diffs and the plan output collapsed below. Identical changes across environments collapse into one row, and sensitive values are redacted before they leave the plan job. For example, a PR that turns off `deletion_protection` on a database shows that field change, in every environment it affects, in a warning box at the top. The comment is updated in place on every push.

This is a sibling of [Kubernetes Manifest Semantic Diff](https://github.com/charalamposlamprou/kubernetes-manifest-semantic-diff). It uses the same comment layout and trust model, and reads `terraform show -json` plans instead of rendered manifests.

## GitHub Actions setup

The review has two halves. Each environment's plan job runs the **analyze** action after `terraform plan`, while it still has cloud credentials. The action turns the plan into a redacted report and uploads only that report. A separate **publish** job, with `pull-requests: write` and no cloud credentials, renders the comment from those reports. Save the example as **`.github/workflows/terraform-plan-review.yaml`** and adapt the matrix, roles and paths. [Complete caller YAML](examples/consumer-workflow.yaml)

```yaml
jobs:
  plan:
    if: github.event.pull_request.head.repo.full_name == github.repository
    strategy:
      matrix:
        include:
          - { env: staging, dir: infra, role: "arn:aws:iam::111111111111:role/terraform-plan-readonly" }
          - { env: production, dir: infra, role: "arn:aws:iam::222222222222:role/terraform-plan-readonly" }
    environment: ${{ matrix.env }}-plan
    permissions:
      contents: read
      id-token: write
    steps:
      # checkout, configure-aws-credentials, setup-terraform, then:
      #   terraform init -backend-config="envs/$ENV.backend.hcl"
      #   terraform plan -lock=false -var-file="envs/$ENV.tfvars" -out="$RUNNER_TEMP/plan.tfplan"
      #   terraform show -json …  > plan.json;  terraform show -no-color … > plan.txt
      - uses: charalamposlamprou/terraform-plan-semantic-diff/analyze@<release SHA>
        with:
          name: ${{ matrix.env }}
          plan-json: ${{ runner.temp }}/plan.json
          plan-text: ${{ runner.temp }}/plan.txt
          base-config: .base/.plan-diff.yaml

  review:
    needs: plan
    if: always() && needs.plan.result != 'skipped' && needs.plan.result != 'cancelled'
    permissions:
      contents: read
      pull-requests: write
    uses: charalamposlamprou/terraform-plan-semantic-diff/.github/workflows/plan-diff-publish.yaml@<release SHA>
    with:
      fail-on: caution
```

Pin both references to the same release commit SHA rather than a tag, because a tag can be moved. The example works with one root and per-environment `envs/<env>.tfvars` and `envs/<env>.backend.hcl` files, as in [examples/terraform](examples/terraform). For one root per environment, set each matrix entry's `dir` to that root.

### Run your first review

1. Create a read-only plan role per account. It needs to read state and refresh resources, not to write or lock state, so the example plans with `-lock=false`. Trust it for GitHub OIDC from this repository and the `<env>-plan` environment only.
2. Protect those environments in the repository settings. Required reviewers or branch rules decide who can make a plan run with cloud credentials.
3. Merge the workflow into the default branch, then open a pull request that changes your Terraform. The bot posts one comment and updates it on every push. An errored plan fails its plan job and appears in a caution box. `fail-on` decides whether warnings or cautions fail the review check.

## How a review works

```mermaid
flowchart LR
    E[pull_request event] --> P1[Plan job · staging<br/>read-only OIDC role]
    E --> P2[Plan job · production<br/>read-only OIDC role]
    P1 --> A1[analyze: field diff, risk rules,<br/>redaction of every secret literal]
    P2 --> A2[analyze: field diff, risk rules,<br/>redaction of every secret literal]
    A1 --> R[Redacted reports only<br/>one-day artifacts]
    A2 --> R
    R --> V[Publish job · no cloud credentials<br/>validates every report]
    V --> C[Create or update one comment<br/>full review in the job summary]
```

Each environment is planned and analyzed on its own. The analyze step reads `resource_changes`, `resource_drift`, `output_changes`, `variables`, `configuration` and `errored` from the plan JSON. It walks each resource's `before` and `after` together with `before_sensitive`, `after_sensitive` and `after_unknown`, and produces rows such as `ingress[0].cidr_blocks[1]` or `tags["kubernetes.io/role"]`. Fields named in `replace_paths` are marked "forces replacement" and listed first. For new and replaced objects, values known only after apply are counted rather than listed. Pure no-ops are skipped, moves (`previous_address`) and imports (`importing`) are reported, and replacements keep their order (destroy then create, or create before destroy).

The comment is risk-first. A caution box lists errors and data loss, a warning box lists changes that need a second look, and a table lists what changed and where. A change that is identical in several environments is one row that names each of them. Creates and destroys collapse by address; their contents are in the full changes. Rows are sorted with risky changes first, then destroys and replaces, creates, updates and the rest. One collapsed section holds Terraform-style diffs for every environment, and each environment's plan output, with terminal colours stripped, is collapsed below it.

### What triggers a caution

- A plan that Terraform marks as `errored`.
- Destroying or replacing a stateful resource: RDS and Aurora, DynamoDB, S3 buckets, EFS, FSx, EBS, ElastiCache, MemoryDB, MSK, OpenSearch, Redshift, DocumentDB, Neptune, KMS keys, Secrets Manager secrets, ECR repositories, Route 53 zones, CloudWatch log groups and backup vaults. The list also covers the Google Cloud and Azure equivalents, such as Cloud SQL, Spanner, BigQuery, GCS buckets, Azure SQL and PostgreSQL, Cosmos DB, storage accounts and Key Vault. Add types with `statefulTypes`.

### What triggers a warning

- Any other destroy or replace.
- IAM and policy changes: `aws_iam_*`, `*_iam_*`, role assignments and definitions, bucket, queue, topic and KMS policies, other `*_policy` resources, and any changed `*policy` field.
- Internet exposure: an inbound rule or source field set to `0.0.0.0/0` or `::/0` (`*` or `Internet` for Azure), `publicly_accessible`, public IP flags, a disabled S3 public access block, public ACLs, and `allUsers` grants. Egress rules, routes and deny rules are not exposure.
- Weakened protection on an existing resource: `deletion_protection` off, `skip_final_snapshot` on, `force_destroy` on, encryption off, key rotation off, versioning suspended, point-in-time recovery off, or `backup_retention_period` to 0.
- In production environments: a drop in capacity (`desired_count`, `min_size`, `max_size`, `desired_capacity`, `allocated_storage` and similar) and any instance class or type change.
- Drift: an object deleted outside Terraform, or changed outside Terraform in an attribute that the plan changes or that Terraform marks relevant. Refresh noise, such as `null` becoming `[]` or computed timestamps, is left out.

Sensitive fields still raise these warnings, but the warning shows `[redacted]` instead of their values. An environment counts as production when its name is in `productionEnvironments` (default `prod` and `production`, compared case-insensitively).

## Try the sample

Use Python 3.12 or newer. [examples/plans](examples/plans) holds staging and production plans for the patch in [examples/review.patch](examples/review.patch), which:

- turns off `deletion_protection` on the database, while the database password rotates;
- opens the bastion's SSH rule to `0.0.0.0/0`;
- replaces the bastion with a new AMI;
- creates an IAM policy;
- destroys a production-only S3 bucket;
- moves the NAT gateway;
- lowers production's ECS `desired_count` from 6 to 3.

Someone also tagged the worker auto scaling group by hand, so the plan reverts drift. The plans were produced by real Terraform on AWS Emulator from [examples/terraform](examples/terraform), then trimmed, with emulator IDs replaced by realistic ones. The passwords in them are deliberately fictitious.

```sh
git clone https://github.com/charalamposlamprou/terraform-plan-semantic-diff.git
cd terraform-plan-semantic-diff
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
for env in staging production; do
  plan-diff analyze "$env" "examples/plans/$env.json" --text "examples/plans/$env.txt" -o "$env.report.json"
done
plan-diff render staging.report.json production.report.json
```

The reports contain no password. Compare `grep -c Secret examples/plans/production.json` with `grep -c Secret production.report.json`.

## Configure the review policy

Place `.plan-diff.yaml` at the root. Every key is optional.

```yaml
version: 1
productionEnvironments: [production]
sensitiveAttributes:
  - aws_ssm_parameter.value
  - "*.master_password"
statefulTypes:
  - aws_timestreamwrite_table
ignoreAddresses:
  - null_resource.*
```

| Option | Behavior |
|---|---|
| `productionEnvironments` | Environment names that get capacity and size warnings. Defaults to `prod` and `production`. |
| `statefulTypes` | Resource type globs whose destroy or replace is a caution, added to the built-in list. |
| `sensitiveAttributes` | `type.path` globs to redact even when the provider does not mark them sensitive, e.g. `aws_ssm_parameter.value`. A match on a block redacts all of it. Their values also join the secret literals. |
| `ignoreAddresses` | Address globs that never raise warnings or cautions. They still appear in the table. An errored plan is never ignored. |

When the action also gets the base branch's file through `base-config`, the policy is combined so that a pull request can only add protection. `productionEnvironments`, `statefulTypes` and `sensitiveAttributes` are the union of both files, and the base file's defaults still count. `ignoreAddresses` comes from the base file only, so adding an ignore takes effect after it merges.

## Redaction

Terraform writes sensitive values into the plan JSON in clear text, including sensitive variables and outputs. Redaction happens in the plan job, and no raw value leaves the analyze step:

- A field that Terraform marks sensitive, at any depth, shows `[redacted]` on both sides. A changed sensitive field reads "changed (value hidden)".
- Every sensitive literal in the plan is collected from resources, drift, prior and planned state, sensitive outputs, sensitive root variables and `sensitiveAttributes` matches. Any other displayed value or warning value that contains one is redacted, and so is any plan-text line holding one. Text before ` = ` is kept when it is clean.
- Booleans are never secret literals, because a sensitive `true` would otherwise hide every `true`. Numbers and strings of any length are. A short sensitive value such as `1` can therefore hide unrelated values.
- Resource addresses and attribute paths are shown as they are. Keep secrets out of `for_each` keys and map keys.

## Trust and permissions

| Job | Token permissions | Inputs and responsibilities |
|---|---|---|
| Plan, per environment | `contents: read`, `id-token: write` | Runs the PR's Terraform with a read-only cloud role. The analyze action uses this project's pinned code and hash-locked PyYAML, and uploads one redacted report with one-day retention. The `.tfplan` file and the plan JSON never become artifacts. |
| Publish | `contents: read`, `pull-requests: write` | No cloud credentials. Checks out this project at the called workflow's SHA, validates each report's schema, renders bounded Markdown with every untrusted string encoded, and creates or updates one comment. |
| Engine tests | `contents: read` | Runs on pull requests without secrets or write access. |

The workflow triggers on `pull_request`, not `pull_request_target`. `terraform plan` executes the pull request's code: providers and `external` data sources run programs during planning. That code must therefore never run with the base repository's privileges on behalf of a fork. Plan jobs skip forks. Cloud access should come from a read-only role whose OIDC trust is limited to protected `<env>-plan` environments.

Because the plan job runs PR code, a malicious author with push access could forge their own report. The publisher treats reports as untrusted input: it validates the schema and encodes everything it renders. The comment is a review aid for honest changes, not a gate against a hostile author with write access.

The publisher finds its comment by the hidden marker and the `github-actions[bot]` author, then updates it. User-written lookalikes are left alone, and a duplicate the bot made is removed. A closed or superseded pull request is skipped. API calls retry rate limits and server errors, never repeat a POST blindly, and log only the HTTP status, never a response body. The comment stays under 65,000 characters. When it would not, the plan output goes first, then the trailing diffs, with a note. The full review is always written to the job summary.

## Example review

Rendering the sample plans produces the review below, shown down to the collapsed sections. Scan the table for your environment, then open **Full changes by environment** for the Terraform-style diffs.

<!-- terraform-plan-semantic-diff:v1 -->

### Terraform plan review

**14 resource changes** · 2 environments

| Environment | Add | Change | Destroy | Replace | Import | Move |
|---|---|---|---|---|---|---|
| <code>staging</code> | 1 | 3 | 0 | 1 | 0 | 1 |
| <code>production</code> | 1 | 4 | 1 | 1 | 0 | 1 |

> [!CAUTION]
> **Errors or data loss**
> - Destroys stateful <code>aws_s3_bucket.legacy_reports&#91;0&#93;</code> · <code>production</code>

> [!WARNING]
> **Needs a careful look**
> - Replaces <code>aws_instance.bastion</code> (<code>ami</code> forces replacement) · <code>staging</code>, <code>production</code>
> - Internet exposure: <code>aws_security_group.bastion</code> <code>ingress&#91;0&#93;.cidr_blocks&#91;0&#93;</code> <code>10.20.0.0/16</code> → <code>0.0.0.0/0</code> · <code>staging</code>, <code>production</code>
> - IAM: creates <code>aws_iam_policy.ci_deploy</code> · <code>staging</code>, <code>production</code>
> - Protection off: <code>aws_db_instance.main</code> <code>deletion_protection</code> <code>true</code> → <code>false</code> · <code>staging</code>, <code>production</code>
> - Capacity drop: <code>aws_ecs_service.api</code> <code>desired_count</code> <code>6</code> → <code>3</code> · <code>production</code>
> - Changed outside Terraform: <code>aws_autoscaling_group.workers</code> <code>tag&#91;1&#93;.key</code> (+2 more) · <code>staging</code>, <code>production</code>

| What changed | Where |
|---|---|
| **Destroy** <code>aws_s3_bucket.legacy_reports&#91;0&#93;</code> | <code>production</code> |
| **Replace** <code>aws_instance.bastion</code>: <code>ami</code> ami-0a1b2c3d4e5f60718 → ami-0f9e8d7c6b5a49382 (forces replacement) | <code>staging</code>, <code>production</code> |
| **Create** <code>aws_iam_policy.ci_deploy</code> | <code>staging</code>, <code>production</code> |
| **Update** <code>aws_autoscaling_group.workers</code>: <code>tag&#91;1&#93;.key</code> removed, <code>tag&#91;1&#93;.propagate_at_launch</code> removed, <code>tag&#91;1&#93;.value</code> removed | <code>staging</code>, <code>production</code> |
| **Update** <code>aws_db_instance.main</code>: <code>deletion_protection</code> true → false, <code>password</code> changed (value hidden) | <code>staging</code>, <code>production</code> |
| **Update** <code>aws_security_group.bastion</code>: <code>ingress&#91;0&#93;.cidr_blocks&#91;0&#93;</code> 10.20.0.0/16 → 0.0.0.0/0, <code>ingress&#91;0&#93;.description</code> SSH from the office VPN → SSH from anywhere during the VPN migration | <code>staging</code>, <code>production</code> |
| **Update** <code>aws_ecs_service.api</code>: <code>desired_count</code> 6 → 3 | <code>production</code> |
| **Move** <code>aws_nat_gateway.this</code> → <code>aws_nat_gateway.main</code> | <code>staging</code>, <code>production</code> |
| **Output** <code>bastion_public_ip</code> 54.210.17.3 → &#40;known after apply&#41; | <code>staging</code> |
| **Output** <code>db_connection_string</code> changed (value hidden) | <code>staging</code>, <code>production</code> |
| **Output** <code>bastion_public_ip</code> 54.210.17.5 → &#40;known after apply&#41; | <code>production</code> |

## Development and validation

```sh
python -m pip install --require-hashes -r ci/dev.lock
ruff check .
ruff format --check .
pytest --cov=plan_diff --cov-report=term-missing
actionlint
```

The unit tests cover sensitive, unknown and `replace_paths` handling, secret-literal suppression in values and plan text, every risk rule, cross-environment collapsing, the size budget, Markdown escaping and fences, publisher retries and the CLI exit codes. Regenerate dependency locks using `uv pip compile --universal --python-version 3.12 --generate-hashes` on the respective `.in` files.

The end-to-end test plans [examples/terraform](examples/terraform) with real Terraform against [AWS Emulator](https://github.com/aws/aws-emulator). For each environment it applies the root, drifts the worker group, applies `examples/review.patch` with a rotated password, plans and reviews. CI runs it on every pull request.

```sh
make emulator-up     # build and start the emulator on https://127.0.0.1:9297
make test-emulator   # needs terraform and the aws CLI on your path
make emulator-down
```

The test pins AWS provider 6.22.0 through an override file. Later versions read S3 bucket tags through S3 Control, which adds the account ID to the endpoint host, and the emulator's certificate does not cover that name.

## Exit codes and limits

| Command | Exit codes |
|---|---|
| `plan-diff analyze NAME PLAN_JSON [--text PLAN_TXT] [--config] [--base-config] -o REPORT` | 0 written, 1 written for an errored plan, 2 invalid input. Error messages never quote plan content. |
| `plan-diff render REPORT… [-o COMMENT] [--head SHA] [--fail-on never\|warning\|caution]` | 0, 1 when a plan errored or a risk reaches `--fail-on`, 2 for a missing, malformed or duplicated report. |
| `plan-diff publish COMMENT` | 0 written or skipped, 1 on API or context errors. |

A report holds at most 1,000 resource changes, 256 fields per change, 1,000 characters per value and 300,000 characters of plan text. A truncated report is flagged in the comment. These are plan reviews. Apply-time errors, provider-side defaults and changes made between plan and apply are outside what a plan can show.
