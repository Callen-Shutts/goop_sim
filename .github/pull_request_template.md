## What and why

## How it was tested

## Gate
<!-- Paste the table `tools/check.py --gate` printed for the last commit
     (also saved in .git/goop-check/last-summary.md). -->

## Checklist
- [ ] The gate passed on the last commit (table above)
- [ ] New behaviour has tests; changed lines are covered
- [ ] Changes chemistry, contracts, equipment, the store or the reactor model: the gate ran the 300-run beatability check (paste its per-contract table below)
- [ ] Changes what a RunState holds: `SAVE_VERSION` bumped, fixture added
- [ ] Docs updated (ARCHITECTURE for structure, DESIGN for decisions, CHANGELOG for players, a decision record for a big technical choice)
- [ ] UI change: screenshot attached
