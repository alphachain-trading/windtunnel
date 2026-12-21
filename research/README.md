# Research

Research notebooks: each one answers one question with windtunnel. They are research logs,
not tutorials (those are in [`demos/`](/demos/)); notes on literature and tools are in
[`docs/research/`](/docs/research/).

Layout: `research/<nn>-<slug>/` holds one notebook in the jupytext percent format (`# %%`
cells) and, if needed, `.py` files beside it. File names are unique across `research/`:
mypy checks every file as a top-level module.

Protocol, written before the first result:

1. **Question first.** Before each run, the notebook states its question, its metric and
   the snapshot ID it uses.
2. **Hold-out.** The sessions on and after 2022-01-01, up to the snapshot's last session,
   stay untouched until the final check of each question.
3. **Confidence intervals** come from a block bootstrap over trades, pairs or calendar
   periods.
4. **Many variants.** The best of many variants looks better than it is; the Deflated Sharpe
   Ratio (Bailey and López de Prado 2014) corrects for the number of variants tried.
5. **Survivorship bias.** Only companies still listed when a yfinance snapshot is built can
   be in it, so findings are comparisons and method findings (A against B on the same
   universe), never absolute performance claims.
