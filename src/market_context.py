import os, datetime as dt
from statistics import median
from typing import Optional, Dict, Any, List
from .usda_client import UsdaClient, extract_prices

DEBUG = os.getenv("USDA_DEBUG","0") == "1"

# Prefer exact report slugs when we know them; fall back to keyword search otherwise.
PREFERRED_SLUGS = {
    # Flour proxy: Wheat bids
    "00_flour": [
        "AMS_3223",  # Kansas City Board of Trade Daily Wheat Bids
        "AMS_3148",  # Portland Daily Grain Bids
        "AMS_3100",  # Oklahoma Daily Grain Bids
        "AMS_3463",  # Indiana Grain Bids
        "AMS_3186",  # South Dakota Daily Grain Bids
        "AMS_3192",  # Illinois Grain Bids
        "AMS_3167",  # Virginia Daily Grain Bids
        "AMS_3239",  # Wyoming Daily Grain Bids
        "AMS_3878",  # North Dakota Daily Grain Bids
    ],
    # Eggs
    "eggs": ["AMS_3888"],  # Daily National Breaking Stock
    # Tomatoes & Apples: broad retail specialty crops fallback
    "tomato_sauce": ["FVWRETAIL"],
    "apples": ["FVWRETAIL"],
    # Kalamata olives: likely none—leave empty to fall back to keywords and probably print "no context"
    "kalamata_olives": [],
}

# Fallback keyword strategy if preferred slugs don't yield data
KEYWORDS = {
    "tomato_sauce": ["Tomato","Vegetable","Shipping","Terminal","Retail"],
    "00_flour": ["Grain","Wheat","Bids"],
    "eggs": ["Egg","Breaking Stock","Poultry"],
    "kalamata_olives": ["Olive","Oil","Specialty"],
    "apples": ["Apple","Fruit","Retail"],
}

# Commodity term to try as a filter; if it returns 0 observations, we'll retry without it.
COMMODITY_TERM = {
    "tomato_sauce": "Tomatoes",
    "00_flour": "Wheat",
    "eggs": None,        # many egg reports use classes; omit commodity filter to be safe
    "kalamata_olives": "Olive Oil",
    "apples": "Apples",
}

def _choose_first_with_data(client: UsdaClient, slugs: List[str], commodity: Optional[str], start: dt.date, end: dt.date):
    """Try each slug; return (slug_id, slug_name, prices) for the first that yields data."""
    for slug in slugs:
        try:
            payload = client.fetch_report_window(slug, commodity=commodity, start=start, end=end, all_sections=True)
            prices = extract_prices(payload)
            if DEBUG:
                print(f"[USDA] try slug={slug} commodity={commodity} obs={len(prices)}")

            # If no prices and we used a commodity filter, retry without it (some reports ignore 'commodity')
            if not prices and commodity:
                payload = client.fetch_report_window(slug, commodity=None, start=start, end=end, all_sections=True)
                prices = extract_prices(payload)
                if DEBUG:
                    print(f"[USDA] retry slug={slug} (no commodity) obs={len(prices)}")

            if prices:
                # Get a human-readable title even if payload is a list of sections
                slug_name = None
                if isinstance(payload, dict):
                    slug_name = payload.get("report_title") or payload.get("slug_name") or slug
                elif isinstance(payload, list) and payload and isinstance(payload[0], dict):
                    slug_name = payload[0].get("report_title") or payload[0].get("slug_name") or slug
                else:
                    slug_name = slug
                return slug, slug_name, prices

        except Exception as e:
            if DEBUG:
                print(f"[USDA] error fetching slug={slug}: {e}")
            continue
    return None, None, []


def _keyword_discovery(client: UsdaClient, ing: str) -> List[str]:
    kws = KEYWORDS.get(ing, [])
    reps = client.find_reports(kws) if kws else []
    if DEBUG:
        print(f"[USDA] keyword discovery {ing} -> {len(reps)} candidates")
        for r in reps[:5]:
            print("   -", r.get("slug_id"), r.get("report_title") or r.get("slug_name"))
    return [r.get("slug_id") for r in reps]

def get_market_context(ingredient: str, lookback_days: int = 30) -> Optional[Dict[str,Any]]:
    client = UsdaClient()
    end = dt.date.today()
    start = end - dt.timedelta(days=lookback_days)
    commodity = COMMODITY_TERM.get(ingredient)

    # 1) Try preferred slugs first (fast, deterministic)
    preferred = PREFERRED_SLUGS.get(ingredient, [])
    slug, slug_name, prices = _choose_first_with_data(client, preferred, commodity, start, end)

    # 2) If no luck, try keyword-discovered slugs
    if not prices:
        discovered = _keyword_discovery(client, ingredient)
        slug, slug_name, prices = _choose_first_with_data(client, discovered, commodity, start, end)

    if not prices:
        return {"commodity": commodity or ingredient, "slug_id": None, "slug_name": None, "avg_price_30d": None}

    ref = median(prices)

    # previous 30d trend (try same slug; omit commodity if needed)
    prev_start = start - dt.timedelta(days=lookback_days)
    prev_end = start - dt.timedelta(days=1)
    try:
        prev_payload = client.fetch_report_window(slug, commodity=commodity, start=prev_start, end=prev_end, all_sections=True)
        prev_prices = extract_prices(prev_payload)
        if not prev_prices and commodity:
            prev_payload = client.fetch_report_window(slug, commodity=None, start=prev_start, end=prev_end, all_sections=True)
            prev_prices = extract_prices(prev_payload)
        prev_ref = median(prev_prices) if prev_prices else None
    except Exception:
        prev_ref = None

    trend = ((ref - prev_ref) / prev_ref * 100.0) if (prev_ref and prev_ref > 0) else None

    return {
        "commodity": commodity or ingredient,
        "slug_id": slug,
        "slug_name": slug_name or slug,
        "avg_price_30d": ref,
        "trend_pct_vs_prev_30d": trend,
        "observations_30d": len(prices),
    }
