# Target AWS architecture

Internal reference for the backend build. A visual version is in `frontend/concepto-con-arquitectura.html` (do not show it in the demo).

## The core principle
**The decision is synchronous.** The processor or wallet calls a private API **before** authorizing and waits for APPROVE / REVIEW / BLOCK. Streams and events come **after** the decision (logging, cases, dashboards). If a consumer scored transactions off a Kinesis stream, fraud would only be alerted after the fact, which is exactly what the client does not want.

```
Wallet/processor ──request──▶ API Gateway (+WAF, mTLS) ──▶ Lambda decision engine ──response (<300 ms)──▶
                                                              │ reads: DynamoDB (profiles, velocity counters)
                                                              │        AppConfig (rules, sensitivity, modules)
                                                              │        model (XGBoost, bundled in Lambda or SageMaker endpoint)
                                                              ▼ after responding
                                                        EventBridge ──▶ Step Functions (case) ──▶ Bedrock (report) ──▶ console
                                                                    ──▶ Data Firehose ──▶ S3 (audit log, Object Lock) ──▶ Athena / QuickSight
Analyst decisions ──▶ labels ──▶ SageMaker Pipelines (retrain) ──▶ Model Registry (approval) ──▶ new model version
Admin rule changes ──▶ AppConfig (versioned, rollback) ──▶ decision engine within seconds
```

## Services per module
Module names match the console's **Módulos** tab.

| Module | Services | Role |
|---|---|---|
| **Base: monitoring + rule-based blocking** (always included) | API Gateway, WAF, Lambda, DynamoDB, AppConfig, EventBridge, Amplify Hosting + Cognito, Data Firehose + S3 | Real-time decision, rules, console, audit log |
| **ML score** | SageMaker AI (Training, Pipelines, Model Registry), Model Monitor, Glue | Anomaly detection at first, supervised model once labels exist; retraining from analyst decisions |
| **AI explanation** | Bedrock (with Guardrails) | Writes each case's report **only** from the transaction data, SHAP contributions and rules that fired; off the synchronous path |
| **Case management** | Step Functions, SNS | Case flow, analyst notification, customer confirmation in the wallet |
| **Regulatory reports** | SageMaker Clarify, Model Cards, Athena | Global importance and bias, model documentation, due-diligence reports |
| **Business indicators** | QuickSight, CloudWatch, X-Ray | % intercepted, USD avoided, false positives, latency |
| **Security and operations** (always) | KMS, Secrets Manager, VPC + PrivateLink, CloudTrail, Security Hub, GuardDuty, Control Tower, CDK | Encryption, private traffic, traceability, multi-account IaC deployed **in Quantia's account** |

## ML design
- **Features** (the same ones the console shows):
  - amount vs. the merchant's normal (p95)
  - amount vs. the customer's normal (p90)
  - distinct cards at the merchant in 10 min, **divided by that merchant's normal level** (this is what separates Apple from the unknown hotel)
  - merchant new to the customer
  - new device
  - distance from the previous transaction
  - customer transactions in 10 min
  - card-testing count (charges under USD 2 in 10 min)
  - new destination account (transfers)
- **Cold start:** rules plus an unsupervised anomaly model on day one. Supervised XGBoost once analyst labels accumulate (their volume is small, so the analyst loop is what produces labels).
- **Explainability:** XGBoost `pred_contribs=True` gives per-transaction SHAP values in the same call, cheaply. Clarify covers global/batch reporting.
- **Decision policy:**
  - The model proposes a decision from its probability and the sensitivity thresholds: Conservative 0.85/0.60, Balanced 0.70/0.45, Strict 0.55/0.30 (block/review).
  - Each **active** rule proposes its action.
  - **The strictest proposal wins.** Rules in TEST only log. ALERT never changes the decision.
- Verify with AWS before mentioning Amazon Fraud Detector: our understanding is that it stopped accepting new customers in late 2025.
