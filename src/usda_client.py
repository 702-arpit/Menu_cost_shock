from __future__ import annotations
import os, datetime as dt, re
from typing import List, Dict, Any, Optional
import requests
from requests.auth import HTTPBasicAuth

AMS_BASE = os.getenv("AMS_BASE", "https://marsapi.ams.usda.gov/services/v1.2")
AMS_API_KEY = os.getenv("AMS_API_KEY")

class UsdaClient:
    def __init__(self, api_key: Optional[str] = None, base: str = AMS_BASE):
        self.base = base
        self.api_key = api_key or AMS_API_KEY
        if not self.api_key:
            raise ValueError("Set AMS_API_KEY env var or pass api_key to UsdaClient.")

    def _auth(self):
        return HTTPBasicAuth(self.api_key, "")

    def list_reports(self) -> List[Dict[str, Any]]:
        r = requests.get(f"{self.base}/reports", auth=self._auth(), timeout=30)
        r.raise_for_status()
        return r.json()

    def find_reports(self, keywords: List[str]) -> List[Dict[str, Any]]:
        kw = re.compile("|".join(map(re.escape, keywords)), re.IGNORECASE)
        return [rep for rep in self.list_reports() if kw.search(rep.get("slug_name",""))]

    @staticmethod
    def _fmt(d: dt.date) -> str:
        return d.strftime("%m/%d/%Y")

    def fetch_report_window(
        self, slug_id: int, commodity: Optional[str], start: dt.date, end: dt.date, all_sections: bool = True
    ) -> Dict[str, Any]:
        q = [f"report_begin_date={self._fmt(start)}:{self._fmt(end)}"]
        if commodity:
            q.append(f"commodity={commodity}")
        url = f"{self.base}/reports/{slug_id}?q={';'.join(q)}"
        if all_sections:
            url += "&allSections=true"
        r = requests.get(url, auth=self._auth(), timeout=60)
        r.raise_for_status()
        return r.json()

def extract_prices(payload: Dict[str, Any] | List[Any]) -> List[float]:
    """
    Walk the AMS payload and collect plausible price fields.
    Handles:
      - dict/list schemas
      - numeric fields: price, price_low/high, weighted_average, avg_price, unitPrice, advertisedPrice
      - string prices: "$1.29", "1.29 - 1.99", "0.99 to 1.49"
    Returns a flat list of positive floats.
    """
    import re
    prices: List[float] = []

    def parse_price_str(s: str) -> List[float]:
        # strip currency/unit fluff
        s = s.strip()
        # range formats: "$1.29 - $1.99", "1.29 to 1.99"
        m = re.search(r'([\d\.]+)\s*(?:-|to)\s*([\d\.]+)', s)
        if m:
            a = float(m.group(1))
            b = float(m.group(2))
            return [a, b, (a + b) / 2.0]
        # single like "$1.29" or "1.29"
        m = re.search(r'([\d\.]+)', s)
        if m:
            return [float(m.group(1))]
        return []

    def maybe_collect(k: str, v: Any):
        lk = k.lower()
        # Obvious numeric fields
        numeric_keys = {
            "price", "price_avg", "weighted_average", "avg_price",
            "unitprice", "unit_price", "advertisedprice", "advertised_price",
            "featureprice", "feature_price", "low", "high", "low_price", "high_price"
        }
        # Anything that *contains* 'price' is worth a try (retail reports vary)
        if any(kw in lk for kw in ["price", "avg", "weighted"]):
            if isinstance(v, (int, float)):
                prices.append(float(v))
            elif isinstance(v, str):
                prices.extend(parse_price_str(v))
        elif lk in numeric_keys:
            if isinstance(v, (int, float)):
                prices.append(float(v))
            elif isinstance(v, str):
                prices.extend(parse_price_str(v))

    def walk(x: Any):
        if isinstance(x, dict):
            # capture low/high average when present
            keys_lower = {kk.lower() for kk in x.keys()}
            if "price_low" in keys_lower and "price_high" in keys_lower:
                try:
                    low = x.get("price_low")
                    high = x.get("price_high")
                    if isinstance(low, (int, float)) and isinstance(high, (int, float)):
                        prices.append((float(low) + float(high)) / 2.0)
                except Exception:
                    pass
            # go through every item
            for k, v in x.items():
                maybe_collect(k, v)
                walk(v)
        elif isinstance(x, list):
            for i in x:
                walk(i)

    walk(payload)
    # sanitize
    out = []
    for p in prices:
        try:
            pf = float(p)
            if pf > 0:
                out.append(pf)
        except Exception:
            pass
    return out
