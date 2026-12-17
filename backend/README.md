# Quantia demo backend

Real-time fraud **prevention** backend for the Quantia demo, deployed with CDK into one AWS account. All data is synthetic. The frontend ↔ backend contract is [`docs/api-contract.md`](../docs/api-contract.md).

Current deployment (`insbuilt-dev`, account 280738343811, us-east-1):

| Output | Value |
|---|---|
| ConsoleUrl | https://dascemigictqp.cloudfront.net/ |
| ApiBase | https://zjlr21qt95.execute-api.us-east-1.amazonaws.com/ |
| WsUrl | wss://j535ao8pe3.execute-api.us-east-1.amazonaws.com/demo |

## What runs where

```
POST /v1/decisions ─▶ HTTP API ─▶ Lambda decision ─▶ response (APPROVE / REVIEW / BLOCK)
                                    │ reads  AppConfig (rules, sensitivity, modules; 5 s cache + DynamoDB version pointer)
                                    │        DynamoDB (customer profile, 10-minute counters)
                                    ▼ after deciding
                                  EventBridge bus ─▶ Lambda broadcaster ─▶ WebSocket API ─▶ console
                                                  ─▶ Step Functions case flow (REVIEW/BLOCK) ─▶ Bedrock Haiku 5.5 ─▶ explanation_ready
                                                  ─▶ Data Firehose ─▶ S3 audit log (30-day lifecycle)
Console admin ─▶ HTTP API ─▶ Lambda admin ─▶ rules / policy / modules ─▶ AppConfig hosted version + zero-bake deployment
Simulator (idle until started) ─▶ Lambda sim ─▶ invokes the decision Lambda at rate_per_min, re-invokes itself until stopped or stops_at
CloudFront (OAC) ─▶ private S3 bucket with frontend/ + a deploy-time config.js
```

| Folder | Content |
|---|---|
| `core/quantia_core/` | Pure Python, no AWS imports: synthetic catalog (Faker, 600 customers, plus the fixed cardholder of the console's card payments), generator and the six patterns, feature derivation, heuristic score `heuristica-v0`, rule engine and strictest-wins policy, 30-day synthetic sample, template explanations, LLM prompt and number guardrail. |
| `core/tests/` | Tests proving each pattern gets its intended decision, plus policy, rules, config, KPIs and explanations. |
| `lambdas/` | Handlers: `decision_handler`, `admin_handler` (all other HTTP routes), `sim_handler`, `ws_handler` (connections + broadcaster), `case_handler` (Bedrock + template fallback), `common` (DynamoDB, AppConfig, events). |
| `infra/` | CDK app: `QuantiaDemoBackend` and `QuantiaDemoConsole`. Every resource is tagged `Project=quantia-demo`. |
| `scripts/` | `verify_live.py` (end-to-end check), `reset_demo.py` (clean state before presenting). `core/scripts/gen_catalog.py` regenerates the catalog. |

Notes on behaviour:
- **No ML model in this phase.** `model` comes from a fixed, transparent heuristic with per-feature contributions. `ml` off ⇒ `model: null` and only rules decide.
- **Explanations** use only the decision payload, limited to what the report shows (no distance unless the location is flagged, no minutes, contributions as order and direction only). The model text is rejected if it quotes a number that is not in that payload; then (or if Bedrock fails) the case flow stores a Spanish template and a `status_line` saying so.
- **Rule changes** apply to the next decision: the admin Lambda waits for the AppConfig deployment and writes a version pointer the decision Lambda checks on every call.
- Patterns avoid customers used by the last 40 injections, and the hotel rotates between three unknown hotels, so repeated injections behave the same way.

## Develop and test

```bash
cd backend
uv sync --group dev --group infra
uv run pytest -q
```

## Deploy

Needs the SSO session (`aws sso login --sso-session insbuilt-datalake`), Node for `npx`, and uv. No Docker: the Lambdas need no third-party packages (boto3 comes with the runtime), so the asset is a plain copy of `core/` and `lambdas/`.

```bash
cd backend/infra
npx aws-cdk@latest deploy --all --profile insbuilt-dev
```

`QuantiaDemoConsole` uploads the current `frontend/` (except `concepto-con-arquitectura.html`, which is internal, and `dev/`), replaces `config.js` with the real `apiBase`/`wsUrl`, and invalidates CloudFront. Redeploy it after any frontend change.

Verify and reset:

```bash
cd backend
uv run python scripts/verify_live.py https://zjlr21qt95.execute-api.us-east-1.amazonaws.com/ wss://j535ao8pe3.execute-api.us-east-1.amazonaws.com/demo
uv run python scripts/reset_demo.py --profile insbuilt-dev     # wipes synthetic transactions/cases, restores seed config and change log
```

Useful calls during the demo (the console's presenter bar does the same):

```bash
A=https://zjlr21qt95.execute-api.us-east-1.amazonaws.com
curl -X POST $A/v1/sim/start -H 'content-type: application/json' -d '{"minutes":20,"rate_per_min":40,"auto_fraud":false}'
curl -X POST $A/v1/sim/inject -H 'content-type: application/json' -d '{"pattern":"hotel_varias_tarjetas"}'
curl -X POST $A/v1/sim/stop
```

## Teardown

```bash
cd backend/infra
npx aws-cdk@latest destroy --all --profile insbuilt-dev
```

Buckets auto-empty, the table and log groups are deleted (removal policy DESTROY, no Object Lock). AppConfig environments and the hosted configuration use deletion-protection bypass. If CloudFormation still refuses to delete the configuration profile because of hosted versions created by the admin API, delete them and run `destroy` again:

```bash
APP=$(aws appconfig list-applications --profile insbuilt-dev --query "Items[?Name=='QuantiaDemo-console'].Id" --output text)
PROF=$(aws appconfig list-configuration-profiles --application-id $APP --profile insbuilt-dev --query "Items[0].Id" --output text)
for v in $(aws appconfig list-hosted-configuration-versions --application-id $APP --configuration-profile-id $PROF --profile insbuilt-dev --query "Items[].VersionNumber" --output text); do
  aws appconfig delete-hosted-configuration-version --application-id $APP --configuration-profile-id $PROF --version-number $v --profile insbuilt-dev; done
```

## Cost

Everything is serverless and on demand; nothing runs while the simulator is stopped except storage.

| Item | Expected |
|---|---|
| Idle (S3, DynamoDB storage, CloudFront, log storage) | well under USD 1 per week |
| One 20-minute demo at 40 tx/min (~800 decisions, ~4 Lambda invocations each, DynamoDB writes, EventBridge, Step Functions, Firehose) | a few cents |
| Bedrock Haiku 5.5 explanations (~2,000 input + ~350 output tokens each; USD 0.10 / 0.50 per million tokens) | about USD 0.0004 each |
| AppConfig reads (decision cache refresh every 5 s while traffic flows) | cents per demo |

Expected total for the demo week: **USD 5–15 at most**, mostly from rehearsals and CloudFront/S3 minimums; in practice it should stay near the low end. Destroy the stacks after the demo to stop all charges.
