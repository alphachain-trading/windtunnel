# 0009. Backend choice

## Status

Proposed

Date: 2026-11-15

Amended: 2026-11-27 ([#169](https://github.com/alphachain-trading/windtunnel/issues/169)):
the Python floor is `>=3.13` instead of `>=3.12`.

Amended: 2026-11-29 ([#96](https://github.com/alphachain-trading/windtunnel/issues/96),
[ADR 0001](0001-causality-contract.md)): refits include the first session of the period.

## Context

The Engine is a windtunnel layer; its implementations are backends, each behind a
backend adapter, and no backend types cross the Engine interface
([ADR 0008](0008-architecture.md)). With Portfolio accounting and the Cost model outside
the Engine, a backend only drives the session loop, takes orders and simulates fills
([#4](https://github.com/alphachain-trading/windtunnel/issues/4)).

#4 pre-decided a native backend now and NautilusTrader later as a second backend behind
the same seam. It deferred the spike
[#15](https://github.com/alphachain-trading/windtunnel/issues/15) with the trigger "a
stable NautilusTrader v2 release, or intraday/live becomes a concrete requirement", and
kept the fill convention as the spike's first, hard check.

Facts on the candidates, as of their research:

- NautilusTrader v2 ([#12](https://github.com/alphachain-trading/windtunnel/issues/12),
  [NautilusTrader v2 facts](../research/nautilustrader-v2.md)): still a release
  candidate with breaking changes, Python `>=3.13`, no native next-bar-open fill and no
  flat borrow charge; the workarounds are unproven. Its internal margin checks could
  diverge from Portfolio accounting and reject orders. Intraday and live trading remain
  possible.
- zipline-reloaded ([#13](https://github.com/alphachain-trading/windtunnel/issues/13),
  [engine fallback facts](../research/engine-fallbacks.md)): feature-frozen, no Parquet,
  borrow or live path, and an open fill only through a custom slippage model.

This ADR has its own lifecycle, separate from ADR 0008: the backend choice will likely
be superseded at its trigger; the layers stay. Terms are used as defined in
[GLOSSARY.md](../../GLOSSARY.md). Decided in
[#16](https://github.com/alphachain-trading/windtunnel/issues/16).

## Decision

**Native backend now.** Stage 1 is built on the native backend
(`windtunnel.backends.native`, run config `backend = "native"`), designed so that an
external backend can replace it later. The design protection is mechanical: the Engine
and backend obligations of ADR 0008, checked against the NautilusTrader research, and
the import-linter contracts of
[#49](https://github.com/alphachain-trading/windtunnel/issues/49).

**Stage 1 scope of the native backend** (from #4): daily bars; the fill conventions of
[ADR 0001](0001-causality-contract.md), all three declared, since
[ADR 0007](0007-validation-approach.md) tests under each; one session loop with refits on
the sessions the refit schedule picks and at the first session of the period; market
orders only; no order book. It uses the
reference session loop of `windtunnel.engine`.

**Re-evaluation trigger.** An external backend is reconsidered only on real pain with
the native backend:

- a strategy or use that the native backend would have to be substantially extended or
  rebuilt for, e.g. intraday data or live trading; or
- the native backend proving a bottleneck.

This changes the trigger of #4: a stable NautilusTrader v2 release alone is no longer a
trigger. A stable release removes one objection but creates no need; without real pain a
second backend is cost without benefit.

**Re-evaluation from scratch.** At the trigger, the evaluation starts anew: which
candidates qualify and how each is tested are decided then. The existing checks of #15
(the fill convention first) are starting material, not binding.

**Python and pinning.** The project's Python floor is `>=3.13`, following a three-year
support window per Python release (SPEC 0). There is no release-candidate pin, since no
external backend is adopted.

**License.** NautilusTrader is LGPL-3.0; this matters only if windtunnel is ever
distributed.

**Alternatives considered.**

- NautilusTrader: deferred until the trigger.
- zipline-reloaded: not chosen (#13).
- ML4T Backtest: not evaluated.
- QuantConnect LEAN: a candidate only with real pain in the native backend.

## Consequences

- Stage 1 has no dependency on an external engine library and no release-candidate
  risk; all correctness evidence for the backend is windtunnel's own (ADR 0007).
- The native backend's code must not leak into the Engine interface; ADR 0008's
  obligations and the import-linter contracts guard this.
- #15 becomes the deferred re-evaluation with the trigger above.
- At the trigger, a new ADR supersedes this one.
- Open point, not decided here: the run config's `backend` field is a plain name
  (ADR 0004), while ADR 0004 gives a backend that uses randomness a `seed` parameter. A
  backend with parameters needs `backend` to become a component (import path plus
  parameters), which is a config schema version change. Decided at the trigger.
