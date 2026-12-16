# Starting prompt for a new Claude Code session

Open a session in `/Users/andresfelipecruztorres/Insbuilt/Quantia` and paste:

---

We're building a fraud prevention demo for Quantia, the digital wallet of MMG Bank. The demo is this week. Start by reading `CLAUDE.md` and everything in `docs/`, then open `frontend/consola-demo.html` in the browser to see the console we already have.

The console is currently a single HTML file with a simulator inside the page. I want two things:

1. **A real backend on AWS**, in `backend/`, following `docs/aws-architecture.md` and `docs/api-contract.md`:
   - A transaction simulator (Faker) that streams synthetic transactions and lets me inject the fraud patterns on demand.
   - A synchronous decision API: API Gateway, then Lambda with rules from AppConfig, profiles and counters in DynamoDB, and an XGBoost model trained on the synthetic data, returning per-transaction SHAP values.
   - An event flow after each decision: EventBridge, a case flow, Bedrock explanations, and an S3 audit log.
   - Endpoints for rules, policy, modules, case resolution and KPIs.
   - A live feed to the console over WebSocket.
   - Everything in CDK, deployable into one AWS account.
2. **The frontend connected to that backend.** It must keep the current look and flows (monitoring with live charts, fraud alert, transaction report with manual approval, rule builder, modules). If the backend is unreachable, it falls back to the in-page simulator.

Constraints:
- The client only sees the admin console, in plain Spanish. No AWS details in the UI.
- Admins never edit model weights, only rules, sensitivity, trusted merchants and modules.
- Bedrock explains only from the decision data.
- Keep `docs/api-contract.md` updated with every change to the contract.

Before writing code, give me a short plan: the backend folder structure, the order you'll build in, and what you'll be able to show working end to end first. Ask me for the AWS account, region and profile before deploying anything, and tell me the expected cost. Don't copy code from the clearwave repo without asking me.

---

## Tips
- To have frontend and backend built in parallel by two sessions:
  - Give each session this prompt, plus "work only in `backend/`" or "work only in `frontend/`".
  - Make `docs/api-contract.md` the only file both may edit, and have them announce contract changes.
- Initialize git in this folder (`git init`) before the sessions start editing, so you can review and roll back their changes.
