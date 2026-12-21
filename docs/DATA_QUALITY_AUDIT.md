# Smart Money Terminal v21 — Data Quality Audit

## Implemented in this build

1. Reject an NSE bhavcopy response when its parsed session date does not match the requested date.
2. Reject rows missing required OHLC, traded-quantity, or delivery-quantity values.
3. Validate positive OHLC values and enforce open/close within the day's high-low range (small rounding tolerance).
4. Reject negative quantities, delivery quantity above traded quantity, invalid delivery percentages, and positive delivery against zero traded quantity.
5. Cross-check reported delivery percentage against `DELIV_QTY / TTL_TRD_QNTY * 100` with a 1.1 percentage-point tolerance for rounding/source differences.
6. Resolve duplicate symbol/session rows deterministically, preferring EQ over BE.
7. Replace the deprecated pandas company-name fallback operation; current test run has no warnings.
8. Add SHA-256 hashes for all snapshot data files; reject missing or modified files on load.
9. Bump signal version to v13 so the new logic is not mixed with older signal history.
10. Add a regression test proving snapshot tampering is rejected.

## Verification

- `python -m pytest -q -rs`: **75 passed, 1 skipped**.
- `python -m compileall -q .`: passed.
- Skipped test: real Streamlit integration test, because `streamlit.testing.v1` is not installed in this build environment. The existing fake-Streamlit smoke tests ran.
- Pandas warnings: **0** in the final test run.

## Important limitations — not certified by this audit

- The build does not establish that NSE's public delivery fields identify the buyer; delivery-based flow remains a proxy and cannot prove FII/DII/institutional accumulation.
- Signal thresholds, score weights, trade-plan targets, slippage assumptions, and win rates have not been independently backtested or calibrated in this task.
- Corporate-action adjustment still needs an authoritative, date-effective NSE corporate-action master and independent reconciliation. This change does not certify split/bonus handling.
- External FII/DII, bulk/block, market index, and company fundamentals feeds remain subject to their own source availability, freshness, and schema limitations.
- A full live-network NSE replay and visual browser test were not run. Synthetic unit tests cannot certify real-world market-data accuracy.

## Safe-use rule

Treat signals as research candidates, not guaranteed institutional-flow detection or trade recommendations. Check the displayed as-of date and source notes before acting. If a source is missing or inconsistent, do not interpret a blank/unknown value as zero.
