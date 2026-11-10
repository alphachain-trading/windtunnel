Decides wayfinder ticket #7: where sizing, limits and stops sit between a strategy's decision and its orders. Model: a prop firm, with QuantConnect LEAN's Algorithm Framework as the conceptual reference (not a backend), and OMS-style allocations for netting. Full decision in [ADR 0003](docs/adr/0003-decision-pipeline.md).

## Decision summary

- **Pipeline:** Strategy → intents → Portfolio construction → proposed orders (per intent, signed qty per leg) → Risk manager (per intent: pass / scale / veto) → netting → allocations and orders (at most one per instrument) → Engine. Signals stay inside the strategy; the framework never sees them.
- **Intents:** entry (legs with signed weights, no quantity) or exit (signed quantities per leg). Each carries strategy ID, intent ID and an optional, uninterpreted strategy reference. (strategy ID, intent ID) is unique per run; Run fails fast on a repeat. No adjust intents yet.
- **Placement:** Portfolio construction and Risk manager are pluggable interfaces in the framework, like Strategy; implementations live in a package next to the strategies. Both are pure and depend only on intents, the portfolio view and the data view. Run puts strategy, Portfolio construction, Risk manager and netting together into the decision pipeline. The Engine calls the pipeline and sees only orders with order IDs. Backend adapters wrap the pipeline. The #4 seam is unchanged.
- **Responsibilities:** Portfolio construction decides how much, is the only place where quantities are created, knows no limits, passes exits through unsized, and rejects unsizable entries with a reason. The Risk manager decides whether and at most how much: it sees all proposed orders of the decision, the portfolio view and the data view (no open orders exist at decision time, per ADR 0001). Processing order is exits first, then emission order. It returns pass, scale (factor in (0, 1) plus reason) or veto (reason) per intent. It never enlarges, flips or reshapes an intent and never touches exits; a scale or veto covers all legs.
- **Rounding:** the pipeline applies the scale factor and rounds each leg toward zero; a zero leg turns the intent into a veto. This is the only place rounding happens, and nothing flows back into Portfolio construction.
- **Netting:** a fixed, deterministic framework step after the Risk manager. Allocations (strategy ID, intent ID, signed qty) are crossed or market. Opposite allocations offset as an internal cross; only the net remainder becomes an order. The crossed quantity on the larger side is shared pro rata in whole shares, with the remainder handed out in processing order. Instruments that cancel out completely send no order.
- **Reference price:** one pure function (instrument, fill slot, fill convention, data view) is the only interpretation of the fill convention. The native backend uses it before slippage; crosses settle at it.
- **Internal crosses:** resolved by the bookkeeping module in step 1 of the session that holds the fill slot, at the reference price, with no commission or slippage; they expire if the price is missing. Their outcome is independent of the net order's outcome. Portfolio accounting never books crosses.
- **Net order fills:** fills go to the order's market allocations; commission is shared pro rata, rounded to the cent, with the last allocation taking the difference. Monetary amounts are `Decimal`.
- **Bookkeeping:** blotter and audit trail in normal mode, kept by a module outside the Engine. The pipeline feeds intent fates, proposed orders, allocations and crosses; the Engine feeds orders, fills and expiries by order ID. Audit chain: intent → proposed order → allocation → order → fill or expiry.
- **Feedback:** per intent its fate, per allocation its outcome (filled with qty, price, commission share, crossed or market; or expired), through the fill/expiry channel at the next decision time. Trading PnL is attributable per spread position; borrow and dividends are not attributed to intents.
- **Stops:** stops per spread position belong to the strategy (as exit intents); portfolio-level stops are a later Risk manager feature.
- **Step order:** the pipeline runs in ADR 0001 step 3 after the daily decision; its orders are what step 4 queues.
- **Stage 1:** EqualSize (gross notional N per entry, N · wᵢ / Σ|w| / close, rounded toward zero) and PassThrough, plus netting, allocations, crosses, blotter and audit trail. Required test: opposite intents on one instrument in one decision, with hand-checked quantities, prices and costs per intent.
- **Open points (ADR 0003):** gross/net exposure caps, per-instrument limits with real leg weights, position count caps, group/sector exposure, correlation and dependency checks, drawdown kill switch (Risk manager creating exits), volatility sizing, adjust intents, capital allocation across strategies, allocation of partial fills, attribution of borrow and dividends to intents.

## Glossary, ADR and CLAUDE.md changes (each its own commit)

- `GLOSSARY.md`: "lean own backend" → "native backend" (Backend entry, "lean backend" under Avoid).
- `GLOSSARY.md`, ADR 0001, ADR 0002: "Daily mark" → "Mark-to-market" (no change in substance; both ADRs still Proposed).
- `GLOSSARY.md`: new "Decision pipeline" section with Strategy (Avoid: trader, alpha model), Signal (replaces the legacy Signal entry), Intent, Portfolio construction, Proposed order (Avoid: target position), Risk manager, Allocation, Internal cross, Blotter, Audit trail. Order now carries its allocations. "Target position" is not used.
- ADR 0003 "Decision pipeline" added (Proposed).
- `CLAUDE.md`: glossary rule "Prefer established industry terms. Check every new glossary entry against them and propose better ones where they exist."
- `GLOSSARY.md` (review follow-up): new entries Netting (Avoid: aggregation) and Reference price (Avoid: raw price).
- ADR 0001 (review follow-up): rewrapped the step order paragraph after the rename; formatting only, no change in wording.
- ADR 0003 (review follow-up): open point added: the float/Decimal boundary.

## Comments to post after merge

**On #8:**

> Constraint from [#7 Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7) ([ADR 0003](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0003-decision-pipeline.md)): the run definition names the Portfolio construction and the Risk manager implementation, each with all its parameters, as required fields with no defaults. Stage 1: EqualSize (gross notional N per entry intent) and PassThrough.

**On #9:**

> Constraints from [#7 Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7) ([ADR 0003](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0003-decision-pipeline.md)):
>
> - #7 fixes the strategy's output contract: the strategy emits intents only, never orders or proposed orders. An entry names its legs with signed weights; an exit names signed quantities per leg. Each intent carries a strategy ID, an intent ID and an optional strategy reference (e.g. a spread position ID) that the framework records but does not interpret. (strategy ID, intent ID) is unique within a run; Run fails fast on a repeat. This ticket specifies only the input side (what the strategy sees, when it is called) and the feedback channel.
> - Through the same channel as fills and expiries, at its next decision time, the strategy receives per intent its fate (passed, scaled with factor and reason, vetoed with reason, rejected as unsizable) and per allocation its outcome: filled (quantity, price, commission share, crossed or market) or expired.
> - The Engine calls the decision pipeline (strategy, Portfolio construction, Risk manager, netting), not the bare strategy; a NautilusTrader adapter wraps the pipeline.

**On #10:**

> Constraints from [#7 Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7) ([ADR 0003](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0003-decision-pipeline.md)):
>
> - The run result contains the blotter (all orders with fills and expiries) and the audit trail (each intent's fate, proposed orders, allocations, internal crosses, orders, fills, expiries), already in normal mode.
> - It records which Portfolio construction and Risk manager implementations ran, with their parameters.
> - Monetary amounts (price times quantity, commission, cash, commission shares) are `Decimal`, not float.
> - Open point, not decided: the float/Decimal boundary, i.e. where snapshot prices (float in Parquet) become `Decimal`, and with which precision and rounding.
> - Trading PnL (fills, crosses, commission) is attributable per intent and so per spread position; borrow and dividends are not attributed to intents in Stage 1.

**On #16:**

> Constraints from [#7 Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7) ([ADR 0003](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0003-decision-pipeline.md)):
>
> - The Engine is called with the decision pipeline and receives orders with order IDs; it knows no intents. A backend adapter wraps the pipeline, not the bare strategy.
> - One pure function, reference price (instrument, fill slot, fill convention, data view), is the only interpretation of the fill convention; the native backend uses it for fill prices before slippage.
> - "lean own backend" is now "native backend", to avoid confusion with QuantConnect LEAN.

**On #17:**

> Stage 1 scope from [#7 Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7) ([ADR 0003](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0003-decision-pipeline.md)):
>
> - Portfolio construction and Risk manager interfaces with exactly one implementation each: EqualSize and PassThrough.
> - Netting into allocations and orders, internal crosses resolved in step 1 at the reference price, pro-rata commission shares, blotter and audit trail in a bookkeeping module outside the Engine.
> - One reference-price function shared by the native backend and the crosses.
> - Portfolio accounting keeps monetary amounts as `Decimal`.
> - Open point, not decided: the float/Decimal boundary, i.e. where snapshot prices (float in Parquet) become `Decimal`, and with which precision and rounding.
> - Required test: a synthetic case with opposite intents on the same instrument in the same decision, with hand-checked quantities, prices and costs per intent.

**On #19:**

> Constraints from [#7 Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7) ([ADR 0003](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0003-decision-pipeline.md)):
>
> - StatArb emits intents: entries with leg weights and no size (sizing is Portfolio construction's job), exits with the signed quantities it holds per leg, taken from its allocation outcomes.
> - Stops per spread position (stop-loss, time stop) live in the strategy as exit intents.
> - The unwind policy for one-sided spread fills works on allocation outcomes: a leg's market allocation can expire while its crossed allocation fills, and vice versa.

**On #20:**

> Review criterion from [#7](https://github.com/alphachain-trading/windtunnel/issues/7): check every glossary entry against established industry terms and propose better ones where they exist (now a rule in CLAUDE.md).

## Issue edits after merge ("lean" → "native")

- #3 Notes: "The lean own backend is part of Stage 1" → "The native backend is part of Stage 1".
- #3 "Decisions so far", #4 line: "lean own backend now" → "native backend now". The #13 line keeps the research ticket's title.
- #15 body: "decides for a lean own backend" → "decides for the native backend".
- #16 body: "Backend now: a lean own backend." → "Backend now: the native backend."; "decides for the lean backend" → "decides for the native backend".
- #17 body: "The lean backend is part of Stage 1" → "The native backend is part of Stage 1".
- Comments, closed tickets (#13) and `docs/research/` stay unchanged as historical records.

## Map updates after merge

"Decisions so far" line:

> - [Decision pipeline](https://github.com/alphachain-trading/windtunnel/issues/7): Strategy → intents → Portfolio construction → Risk manager → netting with allocations and internal crosses → orders; both models pluggable (Stage 1: EqualSize, PassThrough); the Engine sees only orders; blotter and audit trail in normal mode; ADR 0003 proposed.

"Not yet specified", backend bullet, append:

> QuantConnect LEAN is a further re-evaluation candidate, only with real pain in the native backend (C# core with a Python bridge).

Fixes #7

🤖 Generated with [Claude Code](https://claude.com/claude-code)

