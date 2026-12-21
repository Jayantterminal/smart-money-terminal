# Fortnightly FPI import audit

Source: NSDL FPI sector-wise reports (Equity, INR Cr), 5 workbooks (31 Jul, 15 Sep, 30 Sep, 15 Oct, 31 Oct).
History `fortnightly_flows.csv` now holds 7 fortnights: 15-Jul, 31-Jul, 31-Aug, 15-Sep, 30-Sep, 15-Oct, 31-Oct 2026
(flow = net investment, auc = assets under custody). Values are kept as printed in the files.

Known gap: the 1-15 Aug 2026 report is missing, so 31-Jul -> 31-Aug skips one fortnight.
Strict "3 consecutive fortnights" checks: 15-Sep, 30-Sep, 15-Oct, 31-Oct are consecutive.
Sector rows differ from the printed Grand Total by at most Rs 5 Cr (rounding in NSDL file).
