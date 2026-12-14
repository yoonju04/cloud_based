# Agentic Failure Handoff — local skeleton

One failure goes from ingest to a stored diagnosis on a laptop. Nothing here calls AWS. Each piece has the same job as one service on the reference-architecture slide, so a later swap is a change of adapter, not a change of the diagnosis code.

The traces are real local-vs-SIL runs of `sil-failure-platform/fidelity`: `fixtures/capsules_esmini/` on esmini (the eval set) and `fixtures/capsules/` on the Python backend (the unit tests, which run without esmini). The fidelity package is not modified. Latency is not injected. A capsule is a handoff only when the same scenario, seed, and stack pass locally and collide in SIL, or the other way around is recorded honestly as `shared` / `none`.

## Architecture

| Local piece | Code | Future AWS service |
| --- | --- | --- |
| Ingest HTTP API | `handoff/api.py` | API Gateway + FastAPI on ECS |
| Event bus | `EventBus.put_event` | EventBridge |
| Queue and dead-letter queue | `MemoryQueue` / `RedisQueue` | SQS + DLQ |
| Investigation steps | `workflow.investigate` | Step Functions, idempotency key = capsule key |
| Evidence tools | `handoff/evidence.py` | Lambda / ECS Fargate tools (MCAP slice, alignment, manifest diff, replay) |
| Policy broker | `handoff/policy.py` | Deterministic policy broker |
| Reproduction and experiments | `handoff/reproduction.py` | ECS Fargate (esmini or the Python world) |
| Investigation agent (sender) and reproduction agent (receiver) | `handoff/harness.py` | Bedrock AgentCore, A2A between the two agents, MCP tool definitions |
| LLM | `handoff/llm.py` | Bedrock Converse (AgentCore). OpenAI-compatible is the other adapter |
| Object store | `S3ObjectStore` (MinIO) | S3 (logs, MCAP, Parquet, baseline) |
| Metadata, hypotheses, audit, RLS | `handoff/db.py` (Postgres) | RDS Postgres with row-level security |
| Handoff page, approval | `handoff/report.py`, `workflow.decide`, `workflow.add_result` | FastAPI, Step Functions wait for a callback |
| Read API | `GET /v1/capsules` | The FastAPI behind the dashboard |
| Tier-2 GPU re-sim | not in this slice | AWS Batch on EC2 G5/G6 |

States the worker runs, in order: `CheckIdempotency`, `LoadEvidence`, `RuleDiagnosis`, `AgentDiagnosis`, `RunExperiments`, `PersistHypotheses`. A second POST of a diagnosed capsule returns `already_processed` and does not run them again. A message that still fails after three attempts is published to `handoff-events-dlq`.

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
python -m handoff.cli convert fixtures/fidelity_esmini -o fixtures/capsules_esmini --revision <git sha>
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

## The screen

`apps/web` reaches this API through `/v1` (`HANDOFF_API_TARGET`, default `http://127.0.0.1:8088`). One process runs the API and the worker on `var/`, without Docker:

```bash
cd pipeline
python -m handoff.cli serve --port 8088
cd ../apps/web && npm run dev
```

Open <http://127.0.0.1:3000> and sign in with a demo account. There is no password; the account picks the screen and the name written on an approval. 정윤주 (테스트팀) lands on **Runs**, 전수빈 (개발팀) on **Failure handoff**.

1. Runs → **캡슐로 받기** on a SIL run. This is the SIMPHERA stand-in: `POST /v1/integrations/simphera/runs/{run_id}` reads a run JSON from `sil-failure-platform/fidelity/records` (`HANDOFF_SIMPHERA_DIR`), the developer's simulator makes the local run, and the capsule is ingested.
2. The worker investigates. When it stores the result, the developer's bell shows **새 인계 카드** (`GET /v1/events`, the audit steps `PersistHypotheses`, `Approval`, `SilSimulatorResult`).
3. The developer approves the run on the test team's simulator. The test team's bell shows the request with the command to run.
4. The test team uploads the run JSON. The conclusion is made again and the developer's bell shows **재실행 결과**.

The earlier screens, on `backend/`, are at `/legacy`.

## Run one case on a laptop, without Docker

```bash
cd pipeline
python -m handoff.cli investigate <capsule folder, or a SIL run .json that came alone>
python -m handoff.cli decide <capsule_key> approve --by <name>     # or decline
python -m handoff.cli result <capsule_key> <run.json>              # the approved run, back from the test team's machine
python -m handoff.cli handoff <capsule_key>                        # print the page again
```

The case is kept in `var/` (`HANDOFF_VAR_DIR`). `--provider openai --model <id>` uses a real model. A SIL record without a local run gets one from the developer's own simulator. On the API the same steps are `GET /v1/capsules/{key}/handoff`, `POST .../sil-simulator/decision` (`{"approved": true, "by": "name"}`), and `POST .../sil-simulator/result`. The approval is recorded with the name that was given; there is no login yet.

The experiments run on esmini, found through `ESMINI_LIB_PATH`. Without it `serve`, `investigate`, and `eval` stop with an error instead of switching quietly; `HANDOFF_SIM_BACKEND=python` picks the Python world of `fidelity` on purpose (the unit tests and the container do this, since the image has no esmini). CARLA is never needed on the laptop.

A capsule is reproduced in the world it came from. A capsule recorded in the Python world runs its experiments there, even with `ESMINI_LIB_PATH` set: in esmini the same measured conditions are a different world and the crash does not come back, so every experiment would say `none`. A CARLA or esmini record runs on esmini. `fixtures/fidelity_esmini/ORIGIN.txt` says how the esmini set was made and why its labels are the Python set's.

## Tests, without Docker

```bash
cd pipeline
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -q
ESMINI_LIB_PATH=/path/to/esminiLib.dll python -m handoff.cli eval
```

`eval` reads `fixtures/capsules_esmini` unless another folder is given, so it needs esmini. The eval command prints accuracy against `expected.json`, agreement with the rules and with the experiments, runs without an answer, replies sent back, tokens, and time. `--model` can be given several times and `--repeat 3` shows whether a model gives the same answer each time. A run without an answer is a miss. The mock scores 1.00 because it is the rules.

`fixtures/carla/` holds two CARLA 0.9.15 captures. Their labels come from the esmini experiments, so they say how well an agent reads the experiments, not whether the experiments are right.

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

A car that is seen early and then hidden again counts from when it was in view without a break. `none` and `shared` are outcomes, not layers. They mean "do not hand this off as a SIL-only failure."

## Reproduction and experiments

For a capsule where only SIL collides, `handoff/reproduction.py` measures the SIL conditions from the trace, puts them into the developer's simulator, and takes them away one at a time.

| Experiment | Layer | Supported when |
| --- | --- | --- |
| `reproduce` | | the same car is hit within 0.1 s of the record |
| `remove_sight`, `remove_sensor` | perception | no run collides without it |
| `replay_software` | planning | the developer's software decides differently on the recorded inputs |
| `remove_brake` | control | no run collides without it |
| `sil_simulator_local` | environment | the test team's simulator collides without the SIL conditions |

If the failure is not reproduced, the `remove_` experiments count for nothing and no layer is named. The last experiment needs the test team's machine. When the capsule's local run came from the same simulator, it is already the answer. Otherwise it waits for a person to approve it, and a returned file is checked to be that run.

Three diagnoses are stored: `rules`, `agent`, and `experiments`. The last one is the conclusion. Code makes it, so a model that fails or is wrong does not change it. When several layers are causes, the first in the order environment, perception, planning, control is primary. On `cut_in_gap_m_14_seed1` that gives perception (the lidar) where the label says control. Both the lidar and the brake are causes there.

## Agent harness

`handoff/harness.py` is a small tool-calling loop, not a framework.

1. The **investigation agent** (`sender`, test team) reads the recorded runs with the evidence tools. It replies with `kind: handoff`: what happened, which evidence the developer needs, and `suspicions`. Each suspicion names the experiment that would check it.
2. The harness attaches the chosen tool results itself, so the model cannot change a number on the way, and marks the handoff `unverified`.
3. The **reproduction agent** (`receiver`, development team) gets only that handoff. It has no tool for the recordings. For a SIL-only failure it gets `run_experiment` and has to run all five, suspected or not. It sees numbers, not the verdict of the code.
4. It replies with `kind: hypothesis`: layer, claim, cited evidence ids, confidence.

The suspicions are not used for any verdict. They are stored as `investigation.json` beside the telemetry, and without the evidence in the `agent` diagnosis (`meta.investigation`), so a reader can compare them with the experiments. There is one development team. Perception, planning, and control are parts of the software to look at, not teams to route to.

Each call is decided by the policy broker, which gives each agent only its own tools, and is written to the audit log, including denials and errors.

An answer is sent back with the reason when it is not a valid envelope, when a handoff leaves out the results of the runs or has no suspicion for a SIL-only failure, when an experiment is missing, when it cites an evidence id that does not exist or no experiment of its layer, when it contains a number that is not in the tool results, or when `shared` contradicts the recorded verdicts. The meaning of the sentences is not checked. 429, 5xx, and network errors are tried three times.

Limits, overridable in code: 20 model turns, 30 tool calls, 180 s, 4 replies sent back, 80 simulations. When one is reached the agent is stored as `failed` with the reason, and the rules, the experiments, and a finished handoff stay.

The mock provider is a script. It requests the five tools, then one `read_results` for `cap_other`, which the broker denies, hands everything over, runs the experiments, and scores **only the tool JSON** with the rules. It does not open the capsule itself. A test patches a tool result and checks that the hypothesis changes, so a canned label cannot pass.

Tool definitions are MCP-style (`name`, `description`, `inputSchema`) in `TOOL_SCHEMAS`.

### Scores of real models

2026-12-08, prompt `ddfe36e9`, OpenAI.

| Model | 7 fixtures x 3, same as the label | 7 fixtures x 3, same as the experiments | 18 other CARLA captures x 1, same as the experiments | No answer |
| --- | --- | --- | --- | --- |
| gpt-4.1-mini | 13/21 | 16/21 | 10/18 | 4/39 |
| gpt-5.4-mini | 20/21 | 17/21 | 13/18 | 0/39 |
| gpt-5.4 | 18/21 | 21/21 | 18/18 | 0/39 |

The rules alone agree with the experiments on 15 of the 18 captures.

A rerun of gpt-5.4 on the 7 fixtures x 3 on 2026-12-13 gave the same 18/21 and 21/21 with no run lacking an answer, and used 210,199 input and 21,292 output tokens: about 10,000 in and 1,000 out per capsule. Input dominates because every turn sends the conversation and the tool results again. These counts are the baseline for comparing Bedrock models by cost. Those runs were on the Python set.

On the esmini set (2026-12-14, 7 x 3) gpt-5.4 gave the same 18/21 against the labels and 21/21 against the experiments, with no run lacking an answer; the three misses are again `cut_in_gap_m_14_seed1`. It used 205,121 input and 21,117 output tokens in 344 s.

Bedrock and OpenAI on the esmini set, 2026-12-14, prompt `ddfe36e9`, same harness:

| Model | Route | Runs | Same as the experiments | Same as the label | No answer | Replies sent back | Tokens in / out | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-5.4 | OpenAI API | 7 x 3 | 21/21 | 18/21 | 0 | 2 | 205,121 / 21,117 | OpenAI bill |
| Claude Opus 4.6 | Bedrock `global.` | 7 x 3 | 21/21 | 18/21 | 0 | 14 | 402,516 / 53,566 | about $3.35 |
| Claude Sonnet 4.6 | Bedrock `global.` | 7 x 3 | 20/21 | 17/21 | 1 | 37 | 574,951 / 79,427 | about $2.90 |
| Claude Haiku 4.5 | Bedrock `us.` | 7 x 1 | 6/7 | 7/7 | 0 | 12 | 153,981 / 17,748 | about $0.27 |

The misses against the label are all `cut_in_gap_m_14_seed1`, where the experiments say perception and the label says control; Haiku 4.5 got it "right" by following the rules instead of the experiments. Sonnet 4.6's run without an answer wrote a number that is in no tool result (`0.225`) five times and was sent back each time. Costs are at the `global.` list prices for Claude Opus 4.6 ($5 / $25 per million tokens) and Claude Sonnet 4.6 ($3 / $15). The account's quota for Claude Opus 4.6 is 5 requests a minute, and a capsule takes about 10, so the Opus run was spaced with `BEDROCK_MAX_RPM=5` and took 1,303 s; a first run of Opus 4.6 alongside Sonnet 4.6 was throttled and is not in the table.

The prompt was written while looking at the 7 fixtures. The 18 captures (not in this repository) were not used for that, but they are the same two scenarios with other distances and seeds. They are scored against our own experiments, so the last column shows how well a model reads the experiments, not whether these are right. The models' answers do not change the stored conclusion.

### Switching the provider

`HANDOFF_LLM_PROVIDER` selects the implementation of `complete(messages, tools, timeout_s)`. Default is `mock`. No key is committed.

| Value | Environment | Wire shape |
| --- | --- | --- |
| `mock` | none | scripted tool calls, offline |
| `bedrock` | `BEDROCK_MODEL_ID`, `AWS_REGION`, standard AWS credentials | Bedrock Runtime `Converse` |
| `openai` | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL`, `OPENAI_MODEL` | Chat Completions |

```bash
HANDOFF_LLM_PROVIDER=bedrock BEDROCK_MODEL_ID=global.anthropic.claude-opus-4-6-v1 BEDROCK_MAX_RPM=5 AWS_REGION=us-east-2 \
  python -m handoff.cli eval --provider bedrock
```

Notes on Bedrock, checked 2026-12-12 in `us-east-2`:

- Current Claude and OpenAI models are called through an inference profile, not the bare model id. `global.` lets Bedrock pick the region and is billed at the base price; `us.` keeps processing inside the United States and the console lists it about 10% higher. Changing the prefix is the only change.
- Each model needs its Marketplace agreement accepted once per account (`aws bedrock create-foundation-model-agreement`). Claude models older than Opus 4.7 also need the Anthropic use case form (`aws bedrock put-use-case-for-model-access`).
- The request sends no `temperature` (current Claude models refuse a non-default one) and `maxTokens` 16000, because their thinking counts against the cap.
- A Bedrock error is stored with its code and message, for example `model call failed: Bedrock AccessDeniedException: ...`. Errors that cannot succeed on a second try (access, validation, unknown model) are not retried; throttling and timeouts are tried three times.
- Bedrock quotas count requests and tokens per minute. On `ThrottlingException` the harness waits 15 s, then 30 s, instead of 1 s and 2 s. `BEDROCK_MAX_RPM` spaces the calls to the account's requests-per-minute quota (`aws service-quotas list-service-quotas --service-code bedrock`); new accounts start low, for example 5 for Claude Opus 4.6.
- The eval prints input and output tokens separately, so the cost per capsule can be computed from the price list.

The system prompts in `harness.py` tell a real model to return the same envelopes and to cite only `evidence_id`s from tool results. The eval report is how you see whether that model matches the labels. The mock matching the rules is expected: it is the script, not a measured lift.

### How this maps to Bedrock AgentCore

| This loop | AgentCore |
| --- | --- |
| Sender and receiver processes | Two AgentCore agents |
| JSON envelopes (`task_id`, `capsule_key`, `kind`, `payload`) | A2A messages between them |
| `TOOL_SCHEMAS`, `EXPERIMENT_SCHEMAS` | MCP tool definitions the runtime serves |
| `PolicyBroker.authorize` before the function runs | The deterministic broker in front of tool execution |
| `audit_log` rows | The app audit store (tool name, arguments, allow/deny, result) |
| `BedrockProvider.complete` → `converse` | The model call AgentCore already makes |
| Step limits and `timeout_s` | AgentCore invocation limits |

Replacing the mock is the only change required to point the same loop at a model. Moving the two roles into AgentCore later means hosting this loop's prompts and tool schemas there, not rewriting the evidence functions.

## Postgres row-level security

On Postgres, `init_db` enables and forces RLS on `capsules`, `diagnoses`, `hypotheses`, `experiments`, and `audit_log`. A policy keeps rows whose `tenant_id` equals the transaction-local setting `app.tenant`. The API and the worker set that on every transaction and connect as `handoff_app`, a role that is not a superuser (superusers bypass RLS even when it is forced). `DATABASE_ADMIN_URL` is the table owner, used only to create the tables and the policy. SQLite, used by the unit tests, does not support RLS; those tests filter `tenant_id` in the query instead. The demo tenant is `demo`.

## Next steps toward AWS

1. Keep these interfaces and replace the bodies: Redis → SQS (visibility timeout, so a crash between receive and retry cannot drop a message), MinIO → S3, the EventBus body is already a PutEvents shape, `investigate` → a state machine with the six state names above.
2. Read MCAP into the same tick columns the CSV uses. The evidence functions do not need to change if the loader fills `Tick`.
3. Put the sender and receiver on AgentCore. Point `HANDOFF_LLM_PROVIDER=bedrock` first, in this process, before splitting them into two runtimes.
4. Tier-2 re-sim is not built. The place for it is the approved `sil_simulator_local` experiment, which today a person runs by hand: a state that submits an AWS Batch job (CARLA on G5/G6) and waits. Do not add a fake GPU result.
5. The dashboard is not in this slice. `GET /v1/capsules` and `GET /v1/capsules/{key}` are the read API it would call.
6. Customer SIL (SIMPHERA / VEOS) still enters through the connector in the reference slide. This API accepts a capsule folder, which is the handoff object that connector would POST.

## TODO

- SQS visibility timeout (Redis `BLPOP` removes the message immediately).
- MCAP loader.
- Tier-2 Batch re-simulation.
- Dashboard.
- Commit audit rows for a failed attempt that rolls back the diagnosis transaction. Tool-call rows are committed on their own; orchestrator steps inside a failed transaction are not.
- On the account used since 2026-12-12 only Claude Haiku 4.5 answers (since 2026-12-14). Claude Fable 5.2, Opus 5.5, Sonnet 5.5, and Haiku 5.5 have their agreements and the use case form in place but answer `not available for this account`, and Claude Sonnet 4.6 is throttled. A support case is open. Until it is answered the comparison of Claude models cannot be run.


## workflow-v2: the dev ↔ test code loop

The case page walks six stages, each with its owner team, "내 차례", and a 누가/무엇을/왜/다음은 header:

1. **코드 인계** (개발팀) — the code package: version, commit, SUT files and hashes, scenario/parameter/seed, simulators.
2. **클라우드 SIL 실행** (테스트팀) — SIL record vs local run, KPI verdict, condition diff, shared-timeline replay.
3. **AI 분석** (자동, `handoff/codeflow.py`) — first divergence, cause class, the experiments' raw numbers, suspect file + lines,
   and a change that was already run in simulation before it is suggested. Rules over numbers (mock); with Bedrock/OpenAI the
   model only rewrites the explanation from the same facts.
4. **개발팀 수정** (개발팀) — replay + in-browser editor on the suspect file + "새 버전 보내기" (stored as a patch on the case).
5. **재실행** (테스트팀) — one button: the server reruns the new version on the same scenario/seed (`handoff/sandbox.py`
   serves the edited source through an import hook in a child process; no repository file is changed). Optional CARLA rerun
   on the test PC: download `<scenario>_<v>_code.json`, run `python -m handoff.rerun_local <bundle> --backend carla --level sil
   -o <scenario>_sil_carla_<v>.json`, upload it.
6. **결론** — PASS closes the case; FAIL goes back to 3 with the version history.

API: `POST /v1/capsules/{key}/versions`, `POST /v1/capsules/{key}/reruns`, `POST /v1/capsules/{key}/reruns/carla`,
`GET /v1/capsules/{key}/replay`, `GET /v1/capsules/{key}/code`, `GET /v1/capsules/{key}/bundle`. The flow lives in the
`case_flows` table (created by `init_db`, row-level security like the other tables).


## A2A between the team agents, and the local esmini package (workflow-v2)

`handoff/a2a.py`: two agents with Agent Cards and JSON-RPC 2.0 endpoints (Google A2A concepts, minimal).

| Endpoint | What |
| --- | --- |
| `GET /v1/a2a/agents`, `GET /v1/a2a/{test,dev}/.well-known/agent.json` | Agent Cards (name, description, skills) |
| `POST /v1/a2a/test` | test-team agent, skill `request_evidence` (case, version or code_sha, window around contact/brake request, signals) |
| `POST /v1/a2a/dev` | dev-team agent, skill `explain_change` (case, from/to version or an uploaded file) |
| `GET /v1/capsules/{key}/a2a/tasks` | the stored exchanges of a case (JSON-RPC request + response as sent) |
| `GET /v1/a2a/tasks/{id}/artifacts/{name}` | trace_excerpt.csv / trace_excerpt.json / changes.diff |

Methods: `tasks/send` (skill in a `data` part) and `tasks/get`. Answers are built from the stored records by code: every claim in the Korean summary cites the record file and the field or tick row it came from. The workflow sends them itself: a case opens or a rerun fails -> the dev agent asks the test agent for evidence; a version is sent or a file uploaded -> the test agent asks the dev agent to explain the change. The case page shows them in the A2A panel (plain Korean view, artifact links, raw JSON).

`handoff/localpkg.py`: `GET /v1/capsules/{key}/local-package?version=v1[&variant=suggestion|upload:<id>]` returns a zip with the scenario (.xosc + .xodr), the stack code of that version with the edit written in, the fidelity runner, `sil_eval.py` (= `handoff/kpi_eval.py`, the shared PASS/FAIL, min gap, min TTC), `run.sh` / `run_windows.ps1` (fetch esmini v3.12.1 from its GitHub release when missing), `requirements.txt` and a Korean README. The case page has the download buttons in stage 3 (AI 분석) and stage 4 (개발팀 수정).

