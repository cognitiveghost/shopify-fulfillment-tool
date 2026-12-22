# Result self-check and visible data warnings

**Problem.** Analysis fixes bad data quietly and only logs it. Nothing checks the finished result.

**Checks** (`shopify_tool/self_check.py`, run inside `analyse`):
1. Each order has as many lines in the result as in the file, sets counted as their components, rule-added lines left out.
2. No stock left is below zero because the run drew it there.
3. Units given out per SKU are not above opening stock.
4. Every line of a Fulfillable order is listed in stock and has a number for quantity.

**Warnings:** blank stock read as 0, negative stock cell, set defined twice, set cycle, set component without SKU or quantity, invalid rule pattern.

**Where.** `AnalysisResult.checks` and `.warnings`, and the additive `self_check` key in `analysis_stats.json`. Results shows one line that opens the list. A failed check never blocks saving. A check that crashes is reported as not done.

**Reused.** The `.banner` shape and tokens from `kit.css`; the list style of the export check. The line itself is a native `<details>`. `shared/` is untouched.

**Choices to revisit.**
- The line describes the last run. Edits made afterwards are not re-checked.
- A duplicate pair inside an imported sets CSV is still only logged: it happens at import, not in a run.
- Warnings are collected by reading the same inputs again, so analysis itself is unchanged.
- `stock_ledger`: a line whose quantity is not a number can no longer be claimed. Valid data gives the same output.
