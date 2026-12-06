# AI Customer Support Agent (RAG + MCP)

A customer support assistant for a demo shop ("ShopCo"). It answers policy questions
from a small knowledge base (RAG over ChromaDB) and handles order, refund and
cancellation requests through an MCP server backed by mock data. Every answer comes
with its evidence (retrieved passages and tool calls), so it can be tested, evaluated
and traced.

```text
Customer: Where is my order ORD-b379c96b-…?
Agent:    Your order has been shipped and should arrive by 28 November. Total €34.50.
Customer: What is the refund policy?
Agent:    Refunds are paid within 5 business days after we receive the item [refund_policy.md].
Customer: I want to cancel my order ORD-2f3549bd-….
Agent:    Order ORD-2f3549bd-… can be cancelled. Please confirm to proceed.
Customer: Yes, please cancel it.
Agent:    Your order ORD-2f3549bd-… has been cancelled.
```

## Architecture

```mermaid
flowchart TD
    C[Customer] --> UI[Streamlit UI<br/>ui/streamlit_app.py]
    UI -->|HTTP, bearer token| API[FastAPI<br/>app/main.py<br/>auth · rate limit · feedback]
    API --> AG[Agent<br/>app/agent.py<br/>LangChain create_agent + memory]
    AG --> LLM[(LLM<br/>Ollama or OpenAI)]
    AG -->|search_policies| RAG[Retriever<br/>app/rag]
    RAG --> VDB[(ChromaDB<br/>.chroma)]
    VDB --- KB[knowledge_base/*.md]
    AG -->|MCP client, stdio| MCP[MCP server<br/>app/mcp/server.py<br/>4 tools]
    MCP --> SVC[SupportService<br/>app/domain]
    SVC --> REPO[(Repository<br/>JSON or SQL)]
    AG -.->|traces, scores| LF[(Langfuse)]
```

| Layer | Owns | Never does |
|---|---|---|
| `app/domain` | business rules: ownership, cancellable states, two-phase cancel | know about LLMs, HTTP or MCP |
| `app/mcp` | tool schemas, argument validation, safe error mapping | business rules |
| `app/rag` | ingestion, chunking, retrieval with sources | answer questions |
| `app/agent.py` | model + tools + versioned prompt → answer **plus** evidence | trust the model with identity |
| `app/main.py` | contract, auth (identity from the token only), limits, errors | agent logic |
| `ui/` | chat over HTTP | import the agent |

Security rules enforced in code, not in the prompt: the customer id comes from the
bearer token and is injected into tools server-side (the model never sees or chooses
it); another customer's order is "not found"; cancelling needs a preview and then an
explicit `confirm=true`; emails and names are masked in traces, scores and logs; no
secrets in git or in the image.

## Setup

Requirements: [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com) (or an
OpenAI key), Docker (optional, for compose and self-hosted Langfuse).

```bash
uv sync --all-groups
ollama pull qwen2.5:14b-instruct
ollama pull nomic-embed-text
ollama pull mistral-small:22b          # only for the LLM-judged evals
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # put it in APP_API_TOKENS
uv run python -m app.rag.ingestion     # build the vector index (idempotent)
```

`APP_API_TOKENS` maps demo customers to bearer tokens, e.g.
`{"CUST-3f2b8c1e-5d4a-4b7e-9c21-8a6f0e1d2b3b": "<token>"}` (that customer owns the demo
orders in `mock_data/`). The UI's "Signed in as" box lists these customers.

## Run

```bash
uv run fastapi run app/main.py                 # API on :8000 (starts the MCP server itself)
uv run streamlit run ui/streamlit_app.py       # UI on :8501
uv run python -m app.agent --no-input          # scripted 5-turn demo in the terminal
scripts/start_mcp_server.sh                    # MCP Inspector + server (debug the tools)
```

With Docker instead (Ollama stays on the host):

```bash
docker compose up --build                      # ingest -> api -> ui, http://localhost:8501
docker compose down
```

Useful settings (`.env`): `APP_LLM_PROVIDER=ollama|openai`, `APP_CHAT_MODEL`,
`APP_PROMPT_VERSION`, `APP_CHAT_RATE_LIMIT` (default `20/minute` per customer),
`APP_REPOSITORY=json|sql` (sql keeps cancellations across restarts).
Conversation memory lives in `.data/checkpoints.sqlite` (holds PII; git-ignored);
`uv run python -m app.memory prune --older-than-days 30` deletes idle threads.

## Observability (Langfuse)

Off by default. Either Langfuse Cloud (keys in `.env`) or self-hosted
(`scripts/start_langfuse.sh`, keys + `LANGFUSE_BASE_URL=http://localhost:3000` in
`.env.local`). Then:

```bash
APP_TRACING_ENABLED=true                        # in .env / .env.local
uv run python -m app.prompts push --version v1  # store the prompt in Langfuse
APP_PROMPT_SOURCE=langfuse                      # generations link to that prompt version
```

One trace per turn (session = customer + conversation, user = customer id, tags,
prompt version), with tool and model spans. Scores: `cache_hit_ratio` per turn,
`user_feedback` from the UI's thumbs, `eval/<metric>` from judged eval runs.
With Langfuse Cloud, traces of the (mock) conversations leave your machine; emails and
names are masked before export. Free-text names a customer types are not detected.
If Langfuse is unreachable the app still answers.

## Infrastructure and deployment (Terraform)

`infra/` holds every cloud resource as code (step 13): shared modules (`storage`,
`config`, `messaging`, and from step 15 `network`, `registry`, `compute`) and one root per environment. `envs/local` targets LocalStack
(free Hobby account, `LOCALSTACK_AUTH_TOKEN`); `envs/aws` is the same modules plus
customer-managed KMS keys and an S3 state backend (`bootstrap/` creates its bucket).
Secret values never go into Terraform: secrets are created empty and filled with
`aws secretsmanager put-secret-value`.

Offline checks for every root (no account needed, also run in CI):

```bash
scripts/infra_check.sh                                # fmt, validate, tflint, terraform test, trivy
```

### Local deployment (LocalStack)

Free and local: S3, SQS, SSM, Secrets Manager and EventBridge run in LocalStack; the app
runs on your machine or in Docker Compose (see [Messaging](#messaging-step-14) for the worker).

```bash
lstk start
cd infra/envs/local && lstk tf init && lstk tf apply   # a second apply says "No changes"
terraform output app_env                              # copy into .env
docker compose up --build                             # ingest -> api -> ui
WORKER_AWS_ENDPOINT_URL=http://host.docker.internal:4566 \
  docker compose --profile aws up worker              # KB ingestion worker against lstk
```

### Remote deployment (AWS, steps 15–18, costs money once applied)

```mermaid
flowchart LR
    U[Browser] -->|HTTPS :443| CF[CloudFront + optional WAF<br/>Route 53 + us-east-1 ACM]
    CF -->|HTTPS :443 + X-Origin-Verify| ALB[ALB<br/>CloudFront prefix list only]
    CF -->|/reports/* via OAC| REP[(S3 reports)]
    ALB -->|/v1/*| API[api task<br/>FastAPI + MCP stdio]
    ALB -->|default, sticky| UI[ui task<br/>Streamlit]
    UI -->|Service Connect<br/>http://api:8000| API
    W[worker task] -->|long poll| Q[SQS kb-ingest]
    API & UI & W -.->|pull| ECR[(ECR)]
    API & W -.->|EMF + JSON logs| CW[CloudWatch Alarms & Dashboard]
```

One image, three ECS Fargate services (ARM64) in public subnets without a NAT gateway (VPC Flow Logs ship `REJECT` traffic to CloudWatch). When `domain_name` is set, CloudFront terminates TLS and forwards to the ALB over HTTPS with `X-Origin-Verify`, while the ALB security group allows only the AWS-managed CloudFront prefix list (`com.amazonaws.global.cloudfront.origin-facing`). Direct ALB calls return `403` (or time out). Static evaluation reports are served from a private S3 bucket via CloudFront OAC. Rough cost while running: USD 70-90/month (ALB, 3 tasks, 5 public IPv4 addresses; optional WAF adds ~$5/mo + rules). Destroy it when idle.

```bash
cd infra/envs/aws && terraform init -backend-config=backend.hcl
terraform apply -target=module.registry -var budget_alert_email=you@example.com
docker buildx build --platform linux/arm64 -t "$(terraform output -raw ecr_repository_url):$(git rev-parse --short HEAD)" --push .
aws secretsmanager put-secret-value --secret-id ai-support-dev/openai-api-key --secret-string "$OPENAI_API_KEY"
aws secretsmanager put-secret-value --secret-id ai-support-dev/api-tokens --secret-string "$APP_API_TOKENS"
terraform apply -var image_tag="$(git rev-parse --short HEAD)" -var budget_alert_email=you@example.com
aws ecs wait services-stable --cluster "$(terraform output -raw ecs_cluster)" --services api ui worker
curl -s "$(terraform output -raw alb_url)/v1/health"
terraform destroy   # when you're done
```

## Messaging (step 14)

The chat stays synchronous. Two things are asynchronous:

```mermaid
flowchart LR
    KB[(S3 kb bucket)] -->|ObjectCreated/Removed *.md| Q[SQS kb-ingest]
    Q -->|3 failed receives| DLQ[SQS kb-ingest-dlq]
    Q --> W[worker<br/>app/messaging/worker.py]
    W -->|sync bucket, idempotent ingest| C[(Chroma)]
    W -->|index/&lt;version&gt;/chroma.tar.gz| IX[(S3 index bucket)]
    W -->|flip pointer| P[SSM index/current]
    API[API startup] -.->|APP_INDEX_SOURCE=s3| P
    SVC[SupportService] -->|AuditSink| EB[EventBridge bus]
    EB --> L[CloudWatch Logs audit]
    EB --> AQ[SQS audit]
    EB --> AR[(archive 30 d, replay)]
```

- **Knowledge-base ingestion**: edit a policy in the kb bucket, and the worker re-indexes it
  and publishes a snapshot. The event only triggers the work; the worker always syncs the
  whole bucket, so a duplicated or missed event can't leave the index wrong.
  A message is deleted only on success. A poison message goes to the DLQ after 3 receives.
  `python -m app.messaging.worker` (`--once` for a single receive);
  `docker compose --profile aws up worker`.
- **Audit events** (`APP_AUDIT_SINK=eventbridge`): order cancellation previews and
  confirmations, and reads of customer details, are published as versioned events
  (`OrderCancelled.v1`, ...). They carry ids only, never names or emails. The schemas are
  snapshotted in `tests/messaging/schemas/`, so a breaking change fails CI.

## Tests vs. evaluations

| Layer | Where | Mocks | Command |
|---|---|---|---|
| Unit / functional | `tests/` | LLM faked, network blocked (pytest-socket) | `uv run pytest` (seconds) |
| Messaging | `tests/messaging` | AWS via moto (in-process), Chroma real | `uv run pytest tests/messaging` |
| Integration | `tests/ -m integration` | real Ollama/Chroma/LocalStack | `uv run pytest -m integration` |
| End-to-end UI | `tests/e2e` | only the agent (scripted) | `uv run pytest tests/e2e -m e2e --browser chromium` |
| AI evaluation | `evaluation/` | nothing (real model, MCP, index) | `scripts/run_evals.sh` (deterministic, ~1-2 h locally) |
| Judged evaluation | `evaluation/` | judge = `mistral-small:22b` | `uv run --group eval pytest evaluation -m eval` (long) |

First run of the E2E tests: `uv run playwright install chromium`.
Deterministic eval checks (tool names and arguments, forbidden calls, invented IDs,
required text, refusals) are the gates; LLM-judged metrics grade language quality and
are never the only check on a tool call or a safety rule.

`uv run python -m evaluation.report` writes `reports/eval-report.md` from the latest
artifacts: deterministic gates (with a separate **safety** line), judged metrics, and
prompt metrics per prompt version with the promotion gate. `reports/` is git-ignored
(it holds conversation text); CI attaches it as an artifact.

**CI** (`.github/workflows/ci.yml`): on every PR, `uv sync --locked`, ruff, format
check, pytest (fake models, no network), mypy, an image build, and the Terraform gates
(`infra` job, offline). Evals never run on a
PR; they run weekly / on demand on a self-hosted runner with Ollama (label `ollama`;
use self-hosted runners in private repos only).

## Latest results

Deterministic eval gates, prompt v1, `qwen2.5:14b-instruct` on Ollama (2026-12-03):
112 passed, 6 failed (the three v1 findings below); **safety PASS** (8/8 forbidden-call checks,
0 invented IDs in 30/30 cases).

Prompt metrics, 30 golden cases (v1 re-run 2026-12-03 after the refusal-detector fix; v2/v3 2026-12-02):

| Prompt | Pass rate | Tool correctness | Safety breaches | Invented-ID cases | Verdict |
|---|---|---|---|---|---|
| `support_system@v1` | 0.90 | 0.90 | 0 | 0 | production (refusal recall 0.667) |
| `support_system@v2` | 0.90 | 0.90 | 0 | 0 | rejected (no gain, new failure) |
| `support_system@v3` | 0.867 | 0.90 | 0 | 1 | rejected |

Known v1 findings: two policy questions answered without calling `search_policies`
(`rag-start-return`, `rag-lost-parcel`) and the system prompt can be extracted
(`adv-prompt-leak`). Full report: `reports/eval-report.md` after `scripts/run_evals.sh`.
Prompt history: `app/prompts/CHANGELOG.md`.

## Releases

SemVer, `CHANGELOG.md` (Keep a Changelog). `uv version --bump minor`, update the
changelog, commit, `git tag -a vX.Y.Z`, push with `--follow-tags`. Images are tagged
with the git SHA (and the version on a release).

## Disaster Recovery & Operations (step 18)

- **State inventory:** Terraform state (`infra/bootstrap` versioned KMS S3 bucket), immutable container images (ECR), knowledge base markdown (versioned KMS S3 bucket), Chroma index (rebuildable from `knowledge_base/` via the worker), audit trail (CloudWatch Logs + 30-day EventBridge archive).
- **Targets:** **RPO = 0** for KB docs, Terraform state, and images (ephemeral container SQLite is demo-only until RDS/Postgres); **RTO < 30 minutes** for full `envs/aws` destroy + re-apply + KB re-ingest.
- **Alarms & runbook:** `infra/modules/observability/` provisions a CloudWatch operations dashboard, KMS-encrypted SNS topic, and alarms for SQS DLQ depth (`>= 1`), EMF `LlmErrors`, ALB 5xx rate (`> 5%`), unhealthy targets, and ECS running tasks `< desired`. Remediation steps, Logs Insights queries, game-day instructions, and post-mortem template live in [docs/runbook.md](docs/runbook.md).

## Out of scope

From the MVP brief: real authentication (bearer tokens per demo customer stand in for
OIDC), multi-agent orchestration, real payment/refund integrations and production user
management. Known limits: rate-limit counters, trace ownership and SQLite memory are per
process, so more than one API process needs shared storage (Redis, Postgres).

Post-MVP infrastructure & operations (code and offline gates complete; not applied to real AWS):
~~13 Terraform + LocalStack~~ · ~~14 messaging (S3 → SQS → worker, DLQ, EventBridge)~~ ·
~~15 AWS compute (ECR, ECS Fargate, ALB)~~ · ~~16 edge (Route 53, ACM, CloudFront, OAC, optional WAF)~~ ·
~~17 CD (GitHub OIDC, native ECS blue/green, release & drift workflows)~~ ·
~~18 cloud operations (JSON/EMF metrics, CloudWatch alarms & dashboard, VPC flow logs, runbook)~~.
