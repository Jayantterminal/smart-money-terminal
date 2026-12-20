# Fortnightly FPI import audit

Imported from the two workbooks supplied with this release. The parser uses only NSDL **Equity net investment (INR crore)** for each period. Debt, USD, AUC/holding values and Grand Total are not used as sector flows.

| Source workbook | Fortnight end | Sectors imported | Printed grand total (₹ Cr) | Sum of sector rows (₹ Cr) | Difference (₹ Cr) |
|---|---:|---:|---:|---:|---:|
| JULY 31.xlsx | 2026-07-15 | 24 | 15,559 | 15,560 | +1 |
| JULY 31.xlsx | 2026-07-31 | 24 | 4,640 | 4,642 | +2 |
| oct 15.xlsx | 2026-09-30 | 24 | -21,745 | -21,745 | 0 |
| oct 15.xlsx | 2026-10-15 | 24 | -47,955 | -47,956 | -1 |

The workbook itself has small differences between the sum of sector rows and its printed grand total (maximum absolute difference: ₹2 crore). The imported sector values are preserved as printed; the parser does not force-adjust any sector to make totals match.

Saved history: `fortnightly_flows.csv` (96 rows; four fortnight dates).

The saved dates are 15-Jul, 31-Jul, 30-Sep and 15-Oct 2026. The gap between 31-Jul and 30-Sep means the latest three observations are not three consecutive fortnights. Therefore the strict **Heavy Buying · 3 consecutive fortnights** screen correctly returns no confirmed sectors from the supplied history. Upload the missing fortnight files if available; otherwise continue with each new 15-day report.
