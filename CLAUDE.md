# Quantia fraud prevention demo

Insbuilt is preparing a demo for Quantia, the digital wallet of MMG Bank (lead passed on by AWS). The goal is to show real-time fraud **prevention** on AWS: block before authorization, explain each decision, and let an admin manage rules without a developer. The demo is in the week of 2026-12-15. Implementation would start in January or February 2027.

## Read first
- `docs/client-context.md`: who the client is, what they asked for, and open questions.
- `docs/demo-plan.md`: what the demo shows, the script, and the audience.
- `docs/aws-architecture.md`: target AWS services per module, ML design, decision policy.
- `docs/api-contract.md`: the frontend ↔ backend contract. **Keep it in sync with any change.**

## Layout
- `frontend/consola-demo.html` is **what is shown in the demo**: an admin console only, in Spanish, self-contained, with an in-page simulator. Press P (or open `#presentador`) for the presenter bar that injects fraud.
- `frontend/concepto-con-arquitectura.html` is the same console plus the AWS architecture and services. **Internal only; never show it in the demo.** A private claude.ai artifact exists for it: https://claude.ai/artifact/CcBsUv1AcCSKtv35Tj1o9X
- `backend/` is the AWS backend (see `backend/README.md`).

## Rules for working here
- **Audience:** the client sees a business admin console. No AWS service names, no "score", "SHAP" or "Lambda" wording in the main UI; plain Spanish (risk %, "lo normal", "Bloqueada · fraude").
- **The decision is synchronous** (API call before authorization). Streams and events only carry what happens after the decision.
- **Admins never touch model weights.** They control rules (state ACTIVE/TEST/OFF + action BLOCK/REVIEW/ALERT), model sensitivity, the trusted-merchant list, and modules. The model and active rules each propose a decision; the strictest wins.
- **LLM explanations** (Bedrock) use only the decision payload: feature values, their "normal" reference, SHAP contributions and rules hit. No invented numbers.
- **Data is synthetic** and must be labelled as such. Use Faker-style customers and merchants, and inject fraud patterns on demand. Patterns: amount out of range for the merchant, an unknown merchant charging several cards, card testing, impossible travel, a large transfer to a new account, and the legitimate counterpart (Apple charging several cards).
- **Everything must deploy into one AWS account with IaC (CDK)**, matching the "data and models stay in your account" promise. Ask Andres for the AWS account, region and profile before deploying anything, and say what it will cost.
- **The demo needs an offline fallback:** the console must keep working with its in-page simulator if the backend or network fails.
- Reusable ideas, not code: `github.com/nextwave-2026/clearwave` (Andres's hackathon repo). Its simulator with live injection, hidden ground truth plus evaluator, and LLM evidence guardrails are useful patterns. It has no licence and has co-authors, so do not copy its code without Andres's OK.
