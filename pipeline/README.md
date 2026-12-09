# Agentic Failure Handoff — local skeleton

One failure goes from ingest to a stored diagnosis on a laptop. Nothing here calls AWS. Each piece has the same job as one service on the reference-architecture slide, so a later swap is a change of adapter, not a change of the diagnosis code.

The traces are real local-vs-SIL runs of `sil-failure-platform/fidelity` on the Python backend (no CARLA, no esmini). The fidelity package is not modified. Latency is not injected. A capsule is a handoff only when the same scenario, seed, and stack pass locally and collide in SIL, or the other way around is recorded honestly as `shared` / `none`.

## Architecture

| Local piece | Code | Future AWS service |
| --- | --- | --- |
| Ingest HTTP API | `handoff/api.py` | API Gateway + FastAPI on ECS |
| Event bus | `EventBus.put_event` | EventBridge |
| Queue and dead-letter queue | `MemoryQueue` / `RedisQueue` | SQS + DLQ |
| Investigation steps | `workflow.investigate` | Step Functions, idempotency key = capsule key |
| Evidence tools | `handoff/evidence.py` | Lambda / ECS Fargate tools (MCAP slice, alignment, manifest diff, replay) |
| Policy broker | `handoff/policy.py` | Deterministic policy broker |
| Sender and receiver | `handoff/harness.py` | Bedrock AgentCore, A2A between the two agents, MCP tool definitions |
| LLM | `handoff/llm.py` | Bedrock Converse (AgentCore). OpenAI-compatible is the other adapter |
| Object store | `S3ObjectStore` (MinIO) | S3 (logs, MCAP, Parquet, baseline) |
| Metadata, hypotheses, audit, RLS | `handoff/db.py` (Postgres) | RDS Postgres with row-level security |
| Read API | `GET /v1/capsules` | The FastAPI behind the dashboard |
| Tier-2 GPU re-sim | not in this slice | AWS Batch on EC2 G5/G6 |

States the worker runs, in order: `CheckIdempotency`, `LoadEvidence`, `RuleDiagnosis`, `AgentDiagnosis`, `PersistHypotheses`. A second POST of a diagnosed capsule returns `already_processed` and does not run them again. A message that still fails after three attempts is published to `handoff-events-dlq`.

## Capsule

A capsule is a folder for one local run paired with the SIL run of the same scenario and parameter.

```
manifest.json     scenario, parameter, seeds, backend, vehicle, sensor, realism, code versions
result.json       collision, contact time, min gap, brake request, first-seen, per mode
telemetry/*.csv   the tick trace (Parquet is written beside it; MCAP later)
capsule.json      the same manifest and result, matching schema/capsule.schema.json
expected.json     eval label only. The ingest API does not read it.
```

The idempotency key is `cap_` plus a hash of scenario, parameter, seeds, backend, realism settings, and the two outcomes. The git revision is stored on the manifest and is not part of the key.

`fixtures/fidelity/` holds the raw `*.json`, `*.progress.jsonl`, and sweep files from:

```bash
cd sil-failure-platform
python -m fidelity.cli run cut_in local --backend python
python -m fidelity.cli sweep cut_in --backend python --seeds 1
```

Regenerate capsules with:

```bash
cd pipeline
python -m handoff.cli convert fixtures/fidelity -o fixtures/capsules --revision <git sha>
```

## Run the demo

Docker Desktop or a Docker engine, from this directory:

```bash
cd pipeline
docker compose up --build -d
docker compose run --rm ingest
```

`docker compose up` starts Postgres (RDS), MinIO (S3), Redis (SQS), the API, and the worker. The first build compiles MinIO from `github.com/minio/minio@RELEASE.2025-10-15T17-29-55Z` because Docker Hub no longer serves `minio/minio` and `dl.min.io` returns 410. The process that runs is the upstream MinIO server. The boto3 client is the same one S3 will use later.

The ingest command is separate. It POSTs the sample cut-in capsule (`cut_in_gap_m_14_seed1`), POSTs it again to show the duplicate is not processed twice, and prints the stored diagnosis.

Host ports, chosen so they do not collide with the compose file at the repo root:

| Service | URL |
| --- | --- |
| API | http://localhost:8088 |
| MinIO API / console | http://localhost:9010 / http://localhost:9011 |
| Postgres | `localhost:5433` user `handoff` / password `handoff` / db `handoff` |
| Redis | `localhost:6379` |

Read it back:

```bash
curl -s http://localhost:8088/v1/capsules
curl -s http://localhost:8088/v1/capsules/<capsule_key>
curl -s http://localhost:8088/v1/capsules/<capsule_key>/audit
```

The sample diagnosis is `control`. Both modes see the other car at t=0 and request braking within 50 ms. SIL speed does not drop until the 150 ms brake dead time has elapsed. On the shorter cut-in (10 m) the sustained pre-impact deceleration is about 4.3 m/s² while the peak that includes the contact sample is about 7.5 m/s². That peak is what `fidelity/cli.py` prints as "strongest braking". This pipeline reports the two numbers separately.

The hidden-stopped-car capsules are `perception`: SIL does not see the stopped car until the lead moves. Brake lag is a second hypothesis, not the primary one. Cases where both modes pass are `none`. The 8 m cut-in, where both collide, is `shared`.

## Tests, without Docker

```bash
cd pipeline
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -q
python -m handoff.cli eval fixtures/capsules
```

The eval command prints accuracy against `expected.json`, agreement with the rule baseline, citation validity, tool-call count, and policy denials. With the mock provider those numbers are 1.00 accuracy, one denial per capsule (a cross-capsule read), and six tool calls per capsule.

## Evidence and the rule baseline

The tools are ordinary functions:

- `diff_manifest` — vehicle, sensor, and realism fields that differ
- `read_results` — collision, time, min gap, brake request
- `align_timeseries` — local and SIL traces joined on time
- `braking_metrics` — first detection, brake onset, sustained pre-impact deceleration, peak including the contact sample
- `slice_pre_contact` — the window before contact (default 2 s, refused above 8 s)

`handoff/rules.py` is the baseline. It names a layer only from those numbers:

- **perception** — an object is seen late on SIL (the hidden car)
- **control** — the brake request is on time but onset lags by the dead time, or jerk keeps the sustained deceleration below the request before contact
- **environment** — friction actually caps the sustained deceleration below the request. Wet asphalt at 0.8 g does **not** do that here, because 0.8 g is above the 7.5 m/s² request. The rule does not blame the road unless the trace shows the cap.
- **planning** — the brake request itself moves, and detection delay does not explain it

`none` and `shared` are outcomes, not layers. They mean "do not hand this off as a SIL-only failure."

## Agent harness

`handoff/harness.py` is a small tool-calling loop, not a framework.

1. The **receiver** (diagnosis orchestrator) sends an A2A envelope: `task_id`, `capsule_key`, `kind: evidence_request`.
2. The **sender** (evidence extraction) calls tools. Each call is decided by the policy broker and written to the audit log, including denials. The sender replies with `kind: evidence_response` and the tool payloads.
3. The receiver replies with `kind: hypothesis`: layer, claim, cited evidence ids, confidence.

Limits, overridable in code: 8 model turns, 12 tool calls, 20 s. The mock provider is a script. It always requests the five tools, then one `read_results` for `cap_other`, which the broker denies, then it scores **only the tool JSON** with the same rules. It does not open the capsule itself. A test patches a tool result and checks that the hypothesis changes, so a canned label cannot pass.

Tool definitions are MCP-style (`name`, `description`, `inputSchema`) in `TOOL_SCHEMAS`.

### Switching the provider

`HANDOFF_LLM_PROVIDER` selects the implementation of `complete(messages, tools, timeout_s)`. Default is `mock`. No key is committed.

| Value | Environment | Wire shape |
| --- | --- | --- |
| `mock` | none | scripted tool calls, offline |
| `bedrock` | `BEDROCK_MODEL_ID`, `AWS_REGION`, standard AWS credentials | Bedrock Runtime `Converse` |
| `openai` | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL`, `OPENAI_MODEL` | Chat Completions |

```bash
HANDOFF_LLM_PROVIDER=bedrock BEDROCK_MODEL_ID=anthropic.claude-3-5-sonnet-20241022-v2:0 AWS_REGION=us-east-1 \
  python -m handoff.cli eval fixtures/capsules --provider bedrock
```

The system prompts in `harness.py` tell a real model to return the same envelopes and to cite only `evidence_id`s from tool results. The eval report is how you see whether that model matches the labels. The mock matching the rules is expected: it is the script, not a measured lift.

### How this maps to Bedrock AgentCore

| This loop | AgentCore |
| --- | --- |
| Sender and receiver processes | Two AgentCore agents |
| JSON envelopes (`task_id`, `capsule_key`, `kind`, `payload`) | A2A messages between them |
| `TOOL_SCHEMAS` | MCP tool definitions the runtime serves |
| `PolicyBroker.authorize` before the function runs | The deterministic broker in front of tool execution |
| `audit_log` rows | The app audit store (tool name, arguments, allow/deny, result) |
| `BedrockProvider.complete` → `converse` | The model call AgentCore already makes |
| Step limits and `timeout_s` | AgentCore invocation limits |

Replacing the mock is the only change required to point the same loop at a model. Moving the two roles into AgentCore later means hosting this loop's prompts and tool schemas there, not rewriting the evidence functions.

## Postgres row-level security

On Postgres, `init_db` enables and forces RLS on `capsules`, `diagnoses`, `hypotheses`, and `audit_log`. A policy keeps rows whose `tenant_id` equals the transaction-local setting `app.tenant`. The API and the worker set that on every transaction and connect as `handoff_app`, a role that is not a superuser (superusers bypass RLS even when it is forced). `DATABASE_ADMIN_URL` is the table owner, used only to create the tables and the policy. SQLite, used by the unit tests, does not support RLS; those tests filter `tenant_id` in the query instead. The demo tenant is `demo`.

## Next steps toward AWS

1. Keep these interfaces and replace the bodies: Redis → SQS (visibility timeout, so a crash between receive and retry cannot drop a message), MinIO → S3, the EventBus body is already a PutEvents shape, `investigate` → a state machine with the five state names above.
2. Read MCAP into the same tick columns the CSV uses. The evidence functions do not need to change if the loader fills `Tick`.
3. Put the sender and receiver on AgentCore. Point `HANDOFF_LLM_PROVIDER=bedrock` first, in this process, before splitting them into two runtimes.
4. Tier-2 re-sim is not built. The place for it is a new state after `AgentDiagnosis` that submits an AWS Batch job (CARLA on G5/G6) and waits. Do not add a fake GPU result.
5. The dashboard is not in this slice. `GET /v1/capsules` and `GET /v1/capsules/{key}` are the read API it would call.
6. Customer SIL (SIMPHERA / VEOS) still enters through the connector in the reference slide. This API accepts a capsule folder, which is the handoff object that connector would POST.

## TODO

- SQS visibility timeout (Redis `BLPOP` removes the message immediately).
- MCAP loader.
- Tier-2 Batch re-simulation.
- Dashboard.
- Commit audit rows for a failed attempt that rolls back the diagnosis transaction. Tool-call rows are committed on their own; orchestrator steps inside a failed transaction are not.
- A real model has not been scored. The eval harness is ready for that run; it needs credentials in the environment, not in the repo.
