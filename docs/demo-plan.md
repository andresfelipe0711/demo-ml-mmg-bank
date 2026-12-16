# Demo plan

The audience is business people: risk and fraud staff, decision-makers, and possibly the third-party infrastructure provider. **Only the admin console is shown** (`frontend/consola-demo.html`, and later the real app). Architecture and AWS services are not part of the demo; they live in `frontend/concepto-con-arquitectura.html` for internal use and for later technical conversations.

## What the demo looks like (agreed with Andres)
1. **A live stream of transactions.** Most are approved, since fraud is a small share of traffic.
   - At the top, a line chart of transactions per hour today and a chart of each transaction's amount with a moving average. Both refresh with every new transaction.
   - A table shows each transaction: time, customer, merchant, location, channel, amount, risk and status.
2. **A fraud attempt arrives.** It is blocked in real time, a pink alert appears on the dashboard, and the row is marked in the table.
3. **Click the transaction** to open the report:
   - A plain-language explanation written by an LLM, e.g. "Farmacia La Salud normalmente recibe pagos de hasta USD 60 y esta fue por USD 4,956, unas 83 veces más…", plus what to do next.
   - The model's statistics: fraud probability, a comparison of this transaction with what is normal, and each feature's contribution (SHAP).
   - The rules that fired.
   - At the bottom: **Approve manually** (with a required reason) or **Confirm fraud**. Both are logged and feed retraining.
4. **Rules without a developer (Reglas tab):**
   - Build a rule from dropdowns: *If [amount vs. merchant normal] [>] [5] → [Send to review]*.
   - See how it would have performed on the last 30 days.
   - Save it as **In test** (logs matches only) or **Active**. The next transaction is already decided with it.
   - The admin never touches model weights. They control rules (state + action), the model's **sensitivity** (Conservative / Balanced / Strict), and the trusted-merchant list.
   - The model can **suggest** a rule; the admin approves it.
5. **Modularity (Módulos tab):**
   - Pick a plan (Starter / Recommended / Complete) or switch individual modules.
   - Go back to Monitoring: the console now shows only what is included. For example, with ML off the Risk column disappears and only rules decide.
6. **Close** with the one-page executive summary: measurable MVP in USD of fraud avoided, plus AWS funding.

## Suggested script (~20 min)
| Min | Moment | Fraud to inject (P key opens the presenter bar) |
|---|---|---|
| 0–3 | Monitoring running; explain the charts and the table | none (auto fraud off) |
| 3–7 | Amount out of the ordinary → alert → open the report → walk through the explanation and the data | "Monto fuera de lo normal" |
| 7–9 | Apple charges several cards (approved), then the hotel does the same (blocked from the 3rd card) | "Apple…", then "Hotel…" |
| 9–11 | False positive: approve one manually with a reason | any case in review |
| 11–15 | Rules: create one, test it on 30 days, activate it; change sensitivity; approve the model's suggested rule | — |
| 15–18 | Modules: switch from Recommended to Starter and back | — |
| 18–20 | Executive summary and next steps | — |

## Presenter tips
- Press **P** to show or hide the presenter bar; or open the page with `#presentador`.
- Turn **automatic occasional fraud** off while talking and on during Q&A.
- Have a screen recording ready as a backup.
- Say clearly that the data is synthetic. The next step is a PoC on their history, inside their account (PoC Cash funding).

## Message per audience
| Who | Their question | Answer in the demo |
|---|---|---|
| Board / decision-makers | Is it worth it? | KPIs: % intercepted, USD avoided |
| Fraud specialist | Does my job get easier? | Alert + report + one-click resolution |
| Risk / compliance | Can I control and explain it? | Rules tab, sensitivity, audit report |
| Tech / third-party provider | Where does it run? | Handled after the demo, with the architecture page |
