# Quantia (MMG Bank): client context

Source: the handover from AWS (the MMG account team) after their discovery sessions, plus Insbuilt's partner deck from 2 Dec 2026 ("Quantia_Presentacion_Partner_MMG_2026-12-02", Google Slides).

## Who they are
- Quantia is the digital wallet of MMG Bank. Amounts are in USD.
- Their infrastructure is 100% on AWS, but a third-party provider runs it. The internal team has no AWS certifications, so the training path and Immersion Days in the deck matter to them.
- Volume: about 4–5K Visa transactions a month, plus Mastercard, transfers between wallet members, and transfers to other local banks. International transactions come in a later phase, and the architecture must be ready for them.

## Next year's roadmap (3 pillars)
1. Fraud prevention (the priority, and this project).
2. Digital card tokenization.
3. International transactions.

## Today
- Fraud is caught reactively: the intermediary reports it after it happens, and one specialist reviews alerts by hand.
- They have no formal KPI and no latency target. They estimate about 15% of transactions are "problematic", but that figure is rough and needs a definition (fraud? declines? disputes?).
- The KPI they want: **the % of fraud intercepted before it completes**.
- They worry about false positives. Example: Apple charging several cards at once is legitimate; an unknown hotel doing the same should raise an alert.
- Variables they have already identified: location, frequency, amount, known merchant, several cards at the same merchant, and device.

## What they want to see in the demo
1. **Real prevention:** the transaction is blocked in real time, not just alerted afterwards.
2. **An internal admin can create, weight, switch on and switch off rules** (manual or model-generated) without a developer.
3. **The analyst flow when a transaction is blocked:** review it, confirm fraud or authorize it, and the model learns from that decision.
4. **Data and models stay inside their own AWS account.**
5. **Explainable decisions and useful reports for the regulator.** A stricter local due-diligence regulation takes effect next year.
6. **Modularity:** they can start with only the modules they need.
7. An option for managed service or a support plan.

## How they decide
- They are in discovery, comparing about 3 vendors, with no formal requirements document. They are open to the partner helping define the framework and the operating model.
- They want a **short one-page executive summary**, not a long technical deck. The final decision goes to the board.
- NDA: their legal team is checking whether one is needed now. They have historically worked with one vendor under broad contracts, so a multi-vendor evaluation is new for them.
- Their dev team is frozen in December. The plan is to gather requirements now and start in January or February.

## What AWS recommended
- Show real-time blocking and no-code rule management in the demo.
- Bring a one-page executive summary with a measurable MVP (USD of fraud avoided) and the AWS funding scheme that brings implementation cost to zero (MAP Lite for AI Modernization, AI Assessment Funding, GenAI Production Ready, PoC Cash; all subject to AWS approval).
- Propose a draft set of initial rules built on the variables they already identified.

## Open questions to settle with the client
- Can the processor or intermediary call us **before** authorizing (a synchronous pre-authorization hook)? Real blocking depends on it.
- What latency can the processor tolerate?
- What exactly does the ~15% "problematic" figure count?
- How much history is there, and how many fraud cases have been confirmed (needed for supervised training)?
- Who are the contacts for risk/fraud and for AWS infrastructure (the third-party provider)?
