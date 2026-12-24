import numpy as np
import pandas as pd

import market as M


def _series(n, up_after=None):
    a = np.linspace(100, 80, n)                      # falling: 50 DMA below 200 DMA
    if up_after:
        a[up_after:] = a[up_after - 1] + np.arange(1, n - up_after + 1) * 2.0
    return a


def test_dma_state_bearish_bullish_and_fresh_cross():
    assert M.dma_state(np.linspace(100, 80, 150)) == ""                      # too short for a 200 DMA
    assert M.dma_state(np.linspace(100, 80, 300)).startswith("Bearish")
    assert M.dma_state(np.linspace(80, 100, 300)).startswith("Bullish")
    # a clean golden cross: long flat, then a climb
    flat = np.concatenate([np.full(270, 100.0), np.linspace(100, 160, 30)])
    st = M.dma_state(flat)
    assert st.startswith("Golden cross"), st
    death = np.concatenate([np.full(270, 100.0), np.linspace(100, 40, 30)])
    assert M.dma_state(death).startswith("Death cross")


def test_tradingview_links_and_index_table_columns():
    assert M.tv_url("Nifty 50") == "https://www.tradingview.com/chart/?symbol=NSE%3ANIFTY"
    idx = pd.bdate_range("2025-01-01", periods=300)
    closes = pd.DataFrame({sym: np.linspace(100, 150, 300) for _, sym, _, _ in M.INDEXES}, index=idx)
    t = M.index_table(closes)
    assert {"vs_200DMA", "DMA_Cross", "Chart"} <= set(t.columns)
    assert t.vs_200DMA.notna().all() and (t.DMA_Cross != "").all()
    assert t.Chart.str.startswith("https://www.tradingview.com/chart/?symbol=").all()
