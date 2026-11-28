"""Builds data/market_summary.json from the public Verra retirement file. Run: python scripts/build_market_summary.py"""
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
r = pd.read_csv(ROOT / "data" / "verra_retirements_2018_to_2026-11-25.csv")
T = r.retirement_qty_t.sum()
excluded = ["Unnamed / intermediary ref", "Tokenized (wallet address)", "Compliance account (SA carbon tax COAS)", "Carbon intermediary / retailer"]
named = r[~r.sector_class.isin(excluded)]

bins = [0, 10, 100, 1000, 10000, float("inf")]
labels = ["1-10 t", "11-100 t", "101-1,000 t", "1,001-10,000 t", "over 10,000 t"]
r["bucket"] = pd.cut(r.retirement_qty_t, bins=bins, labels=labels)
buckets = [{"label": str(l), "share_retirements": round(float((r.bucket == l).mean()), 4),
            "share_tonnes": round(float(r[r.bucket == l].retirement_qty_t.sum() / T), 4)} for l in labels]

by_buyer = named.groupby("beneficiary_owner_normalised" if "beneficiary_owner_normalised" in named else "beneficial_owner_normalised").retirement_qty_t.sum().sort_values(ascending=False)
sect = named.groupby("sector_class").retirement_qty_t.agg(retirements="size", tonnes="sum", median_t="median").sort_values("tonnes", ascending=False)
yr = pd.to_datetime(r["Retirement Date"]).dt.year
yearly = r.groupby(yr).retirement_qty_t.agg(retirements="size", tonnes="sum")

out = {
    "source": "Verra public registry retirement records, 25 Jan 2018 to 25 Nov 2026 (authors' analysis)",
    "retirements": int(len(r)), "tonnes": float(T),
    "named_buyers": int(len(by_buyer)), "median_total_per_named_buyer_t": float(by_buyer.median()),
    "top10_share_named_tonnes": round(float(by_buyer.head(10).sum() / by_buyer.sum()), 4),
    "share_retirements_le_100t": round(float((r.retirement_qty_t <= 100).mean()), 4),
    "share_tonnes_le_100t": round(float(r[r.retirement_qty_t <= 100].retirement_qty_t.sum() / T), 4),
    "buckets": buckets,
    "top_buyers": [{"name": k, "tonnes": float(v), "share": round(float(v / by_buyer.sum()), 4)} for k, v in by_buyer.head(10).items()],
    "sectors": [{"sector": k, "retirements": int(v.retirements), "tonnes": float(v.tonnes), "median_t": float(v.median_t)} for k, v in sect.head(12).iterrows()],
    "yearly": [{"year": int(k), "retirements": int(v.retirements), "tonnes": float(v.tonnes)} for k, v in yearly.iterrows()],
    "pakistan_retirements": int((r.Country == "Pakistan").sum()),
    "pakistan_tonnes": float(r[r.Country == "Pakistan"].retirement_qty_t.sum()),
}
(ROOT / "data" / "market_summary.json").write_text(json.dumps(out, indent=1))
print("wrote data/market_summary.json", out["retirements"], out["named_buyers"], out["top10_share_named_tonnes"])
