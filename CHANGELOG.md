# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/). Prompt versions have their own log in
`app/prompts/CHANGELOG.md` (a prompt change is not a code release).

Release steps (12f): `uv version --bump minor|patch` → update this file → commit →
`git tag -a vX.Y.Z -m "vX.Y.Z"` → `git push --follow-tags` → GitHub Release with
`reports/eval-report.md` attached (automated in step 17). Image tags: the git SHA on
every build, plus `vX.Y.Z` on a release.

## [Unreleased]

### Fixed
- Ollama prompt-cache hits are now reported: `CacheAwareChatOllama` (`app/ollama_cache.py`)
  keeps Ollama's `prompt_eval_cached_count` (dropped by ollama-python 0.6.x and langchain-ollama
  1.2.0) as `input_token_details.cache_read`, so `cache_hit_ratio` in Langfuse is no longer
  always 0.00.

### Added
- Step 18: Cloud operations & observability (`infra/modules/observability/`, `app/metrics.py`, `docs/runbook.md`). Structured JSON log formatter + zero-dependency CloudWatch Embedded Metric Format (`LlmLatencyMs`, `ToolCalls`, `ToolErrors`, `LlmErrors`), KMS-encrypted SNS alarms (DLQ depth >= 1, LLM errors, ALB 5xx rate, unhealthy targets, ECS running tasks < desired), CloudWatch dashboard, VPC Flow Logs (`REJECT` traffic), Secrets Manager CMK encryption, and DR/runbook documentation.
- Step 17: CD & release automation (`infra/bootstrap` GitHub OIDC provider + production deploy & PR plan roles, `.github/workflows/{cd,release,drift}.yml`, `ci.yml` Trivy config + PR plan job) and ECS native `BLUE_GREEN` deployments in `infra/modules/compute/` (green target groups, test listener, bake time, ECS LB infrastructure role).
- Step 16: Edge infrastructure (`infra/modules/dns/`, `infra/modules/edge/`). Route 53 hosted zone & alias A/AAAA records, DNS-validated ACM certificates (regional for ALB `origin.<domain>`, `us-east-1` for CloudFront `support.<domain>`), CloudFront distribution with `AllViewer`+`CachingDisabled` for Streamlit/API, cached `/_stcore/static/*`, private S3 `reports` bucket via Origin Access Control (OAC) on `/reports/*`, optional `CLOUDFRONT` WAFv2 ACL, and two-layer origin protection (`com.amazonaws.global.cloudfront.origin-facing` prefix list + `X-Origin-Verify` header with `403` ALB default).
- Step 15: AWS compute in `envs/aws` (not applied). New modules: `network` (VPC with 2 public
  subnets, no NAT; tasks accept traffic only from the ALB's security group, egress 443 only),
  `registry` (ECR, immutable tags, scan on push, CMK, keep the last 10 images) and `compute`
  (ECS Fargate ARM64: `api`, `ui`, `worker`; separate execution and task roles per service;
  secrets via `secrets.valueFrom`; read-only root filesystem; ALB `/v1/*` → api, default →
  sticky ui; Service Connect `http://api:8000`; circuit breaker with rollback). Compute is
  created only once `image_tag` is set. Optional monthly AWS Budget. `terraform test` for
  each module and for the `envs/aws` wiring.
- Step 14a: async knowledge-base ingestion. S3 event notification (`*.md`) → SQS
  `kb-ingest` (DLQ after 3 receives) → `python -m app.messaging.worker`. The worker syncs
  the bucket, runs the idempotent ingest, deletes a message only on success, then publishes
  a Chroma snapshot (`index/<version>/chroma.tar.gz`) and updates the SSM pointer
  `index/current`. `APP_INDEX_SOURCE=s3` makes the API load that snapshot at startup.
- Step 14b: audit events. `SupportService` takes an injected `AuditSink`
  (`none`/`log`/`eventbridge`). Events: `OrderCancellationPreviewed.v1`,
  `OrderCancelled.v1`, `CustomerDetailsViewed.v1`, carrying ids only. The EventBridge bus
  has rules to CloudWatch Logs and to SQS, plus a 30-day archive for replay. JSON-schema
  snapshots act as the contract test.
- `app/aws.py`: one boto3 client factory. With `AWS_ENDPOINT_URL` set (LocalStack) it
  never sends real credentials.
- `worker` service in compose (profile `aws`, its own Chroma volume).
- Step 13: `infra/` (Terraform 1.17, AWS provider 6.x). Modules `storage`, `config` and
  `messaging`; roots `envs/local` (LocalStack), `envs/aws` (KMS CMK, S3 backend with
  `use_lockfile`) and `bootstrap`. `terraform test` with mock providers; tflint;
  `trivy config`. `scripts/infra_check.sh` and the CI `infra` job run them.

### Changed
- `Dockerfile`: `/app/.data` is a `VOLUME` (seeded with `tmp/`, owned by `app`) and `TMPDIR`
  points into it, so the containers run with a read-only root filesystem.
- Secrets Manager gets a third empty secret: `api-tokens` (the `APP_API_TOKENS` JSON).

### Fixed
- The MCP stdio subprocess now receives an allow-list of environment variables
  (`app.agent.mcp_server_env`): the repository and audit settings plus `AWS_*`. Before, the MCP
  SDK passed only `HOME`/`PATH`/..., so with env-only configuration (containers) the tool
  server silently used defaults: the JSON repository and no audit events. Secrets (LLM key,
  API tokens, Langfuse) are deliberately not passed.

### Changed (step 14)
- Tests clear `AWS_*` variables (no real credentials or endpoints in unit tests).

## [0.12.0] - 2026-12-03 — Step 12: hardening

### Added
- Container image (`Dockerfile`, multi-stage with uv, non-root, no secrets in layers)
  and `compose.yaml` (`ingest` → `api` → `ui`, healthchecks; LocalStack under the
  opt-in `aws` profile). CI builds the image on every PR.
- Per-customer rate limit on `/v1/chat` and `/v1/feedback` (`limits`, moving window):
  `429` + `Retry-After`; `APP_CHAT_RATE_LIMIT`, `APP_FEEDBACK_RATE_LIMIT`.
- `POST /v1/feedback` + thumbs in the UI (`st.feedback`) → Langfuse score
  `user_feedback` on the answer's trace, only for the caller's own traces (404 otherwise).
- Judged eval metrics are pushed as `eval/<metric>` scores onto the eval traces.
- `SqlSupportRepository` (SQLAlchemy 2.x, SQLite) behind the same `SupportRepository`
  protocol; `APP_REPOSITORY=json|sql`, `APP_DATABASE_URL`. All domain tests run against both.
- Playwright E2E journeys (`tests/e2e`, marker `e2e`): policy answer + sources,
  cancel preview → yes → cancelled, thumbs-down reaches the API.
- `app/privacy.py`: one PII mask (emails; `name`/`email` fields, also in escaped JSON)
  used by trace export, feedback comments and a logging filter on every handler.
- FastAPI version comes from the package metadata (one version source).

### Changed
- A model call timeout (`httpx.TimeoutException`) is now a `504`, not a `500`.
- Upgraded langfuse 5.3.0, deepeval 4.3.7, httpx 0.29.0.

## [0.11.0] - 2026-12-03 — Step 11: report, README, CI

### Added
- `python -m evaluation.report` → `reports/eval-report.md` from the eval artifacts
  (deterministic gates with a separate safety line, judged metrics, prompt metrics per
  version + promotion gate). No model calls.
- `scripts/run_evals.sh`: deterministic evals (JUnit) + prompt metrics + report.
- `README.md`; GitHub Actions CI (`.github/workflows/ci.yml`): lint, format, tests,
  mypy on PRs; evals only on a schedule / manual run on a self-hosted Ollama runner.
- mypy now also checks `evaluation/` (strict).

## [0.10.0] - 2026-12-02 — Steps 1–10: MVP

### Added
- Domain service + JSON repository, MCP server (4 tools, two-phase cancel), RAG over the
  policy knowledge base (Chroma), versioned prompts, LangChain agent with memory,
  FastAPI backend with bearer-token identity, Streamlit UI, DeepEval suite + prompt
  quality metrics, Langfuse tracing + prompt management with PII masking.

[Unreleased]: https://github.com/OWNER/ai-customer-support/compare/v0.12.0...HEAD
[0.12.0]: https://github.com/OWNER/ai-customer-support/releases/tag/v0.12.0
[0.11.0]: https://github.com/OWNER/ai-customer-support/releases/tag/v0.11.0
[0.10.0]: https://github.com/OWNER/ai-customer-support/releases/tag/v0.10.0
