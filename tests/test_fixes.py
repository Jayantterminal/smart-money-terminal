import pandas as pd

import fortnightly as FN
import market as M


def test_iso_dates_are_not_read_day_first():
    assert FN.find_dates_in_text("2026-12-05") == [pd.Timestamp("2026-12-05")]
    assert FN.parse_date("05/12/2026") == pd.Timestamp("2026-12-05")
    assert FN._date_of_header("2026-12-05") == pd.Timestamp("2026-12-05")


def test_missing_nifty_sessions_filled_from_nse(monkeypatch):
    days = pd.to_datetime(["2026-12-21", "2026-12-22"])
    monkeypatch.setattr(M, "nse_nifty_close", lambda d: 100.0)
    out = M.fill_from_nse(pd.DataFrame({"Date": days[:1], "Close": [99.0]}), days)
    assert list(out.Date) == list(days) and list(out.Close) == [99.0, 100.0]
