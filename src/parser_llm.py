# src/parser_llm.py
from __future__ import annotations
import os, json, re, requests
from typing import List, Dict, Tuple, Set

# Try to use a light helper that returns inventory names. If it doesn't exist,
# fall back to reading ingredients from CSVs.
try:
    from .io_utils import load_inventory_names
    _HAS_LOAD_NAMES = True
except Exception:
    _HAS_LOAD_NAMES = False
    from .io_utils import load_csvs

from .models import Scenario
import pandas as pd  # used for the narrative helper

# ---------------------- Ollama (strict) ----------------------
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2")

def ensure_model():
    if MODEL != "llama3.2":
        raise RuntimeError(
            f"Invalid model '{MODEL}'. This project requires OLLAMA_MODEL=llama3.2 (no fallback)."
        )

def call_ollama(prompt: str) -> str:
    """
    Deterministic call used for STRICT JSON parsing (temperature 0.0).
    """
    ensure_model()
    url = f"{OLLAMA_URL}/api/generate"
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.0},
    }
    r = requests.post(url, json=payload, timeout=120)
    r.raise_for_status()
    data = r.json()
    return data.get("response", "").strip()

def _call_ollama_narrative(prompt: str) -> str:
    """
    Slightly 'looser' call for narrative wording (still conservative: temperature 0.1).
    Never used for math.
    """
    ensure_model()
    url = f"{OLLAMA_URL}/api/generate"
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1},
    }
    r = requests.post(url, json=payload, timeout=30)
    r.raise_for_status()
    data = r.json()
    return data.get("response", "").strip()

# ---------------------- Prompt ----------------------
SYSTEM_PROMPT = """You are a strict JSON parser for restaurant ops scenarios.
Return ONLY compact JSON with keys: price_shocks (list), delays (list), assumptions (object).
- price_shocks[].ingredient: lower_snake_case string
- price_shocks[].pct: number (percent, e.g., 22 for 22%), optional
- price_shocks[].absolute_delta: number, optional (interpreted as MULTIPLICATIVE FACTOR if between 0 and 3, else additive USD)
- delays[].ingredient: lower_snake_case
- delays[].extra_days: integer
- assumptions.lead_time_threshold_days: integer (default 5 if not specified)
Do not create price_shocks unless the user explicitly mentions a price/cost change.
Do not create delays unless the user mentions delay/backorder/lead time/days.
NO prose, no markdown, no trailing commentary. Only JSON.
"""

EXAMPLE_JSON = {
  "price_shocks": [{"ingredient": "tomato_sauce", "pct": 22}],
  "delays": [{"ingredient": "00_flour", "extra_days": 6}],
  "assumptions": {"lead_time_threshold_days": 5}
}

def build_prompt(user_text: str) -> str:
    return f"""{SYSTEM_PROMPT}

User:
{user_text}

Return JSON, e.g.:
{json.dumps(EXAMPLE_JSON, separators=(",",":"))}
"""

# ---------------------- Heuristics ----------------------
# Currency: "$0.30", "+$0.2", "-$1.00"
_DOLLAR_PREFIX_RE = re.compile(r'(?P<sign>[+\-]?)\s*\$\s*(?P<amt>\d+(?:\.\d+)?)')
# Currency suffix: "0.30 usd", "-0.5 USD"
_USD_SUFFIX_RE   = re.compile(r'(?P<sign>[+\-]?)\s*(?P<amt>\d+(?:\.\d+)?)\s*usd', re.I)
# Percent: "15%", "+15 percent", "−8 pct" (includes Unicode minus)
_PERCENT_RE = re.compile(
    r'(?P<sign>[+\-−]?)\s*(?:(?P<pct>\d+(?:\.\d+)?)\s*%|(?P<pct_word>\d+(?:\.\d+)?)\s*(?:percent|pct))',
    re.I
)
# Delays: "5–6 days" (take upper bound), "6 day(s)"
_DAYS_RANGE_RE   = re.compile(r'(?P<d1>\d+)\s*[–—-]\s*(?P<d2>\d+)\s*days?', re.I)
_DAYS_SINGLE_RE  = re.compile(r'(?P<days>\d+)\s*days?', re.I)
# Threshold: "lead time threshold is 3", "thr 5", "threshold=4"
_THRESH_RE       = re.compile(r'(lead\s*time\s*threshold|threshold|thr)\s*(?:is|=|:)?\s*(?P<val>\d{1,2})', re.I)

POS_WORDS = {"increase","increased","up","surge","raise","raised","jump","higher","hike","spike"}
NEG_WORDS = {"decrease","decreased","down","drop","dropped","cheaper","lower","reduced","cut","discount"}

def _find_currency_amounts(text: str) -> List[float]:
    out: List[float] = []
    for m in _DOLLAR_PREFIX_RE.finditer(text):
        amt = float(m.group('amt'))
        if (m.group('sign') or '') == '-':
            amt = -amt
        out.append(amt)
    for m in _USD_SUFFIX_RE.finditer(text):
        amt = float(m.group('amt'))
        if (m.group('sign') or '') == '-':
            amt = -amt
        out.append(amt)
    return out

def _find_percentages(text: str) -> List[float]:
    vals: List[float] = []
    for m in _PERCENT_RE.finditer(text):
        raw = m.group('pct') or m.group('pct_word')
        if raw is None:
            continue
        v = float(raw)
        sign = (m.group('sign') or '').strip()
        if sign in ('-', '−'):
            v = -v
        vals.append(v)
    return vals

def _extract_days(text: str) -> List[int]:
    """Return list of delay-day values; for a range like '5–6 days', return the UPPER bound."""
    outs: List[int] = []
    for m in _DAYS_RANGE_RE.finditer(text):
        d1, d2 = int(m.group('d1')), int(m.group('d2'))
        outs.append(max(d1, d2))
    for m in _DAYS_SINGLE_RE.finditer(text):
        outs.append(int(m.group('days')))
    return outs

def _find_threshold(text: str) -> int | None:
    m = _THRESH_RE.search(text)
    return int(m.group('val')) if m else None

def _split_clauses(text: str) -> List[str]:
    # Split on punctuation and "and", keeping meaningful chunks
    parts = re.split(r'(?:[;:\.\?\!]|—|–|-|\n)|\s+\band\b\s+', text)
    return [p.strip() for p in parts if p and p.strip()]

def _polarity_for_text(text: str) -> Tuple[bool,bool]:
    tl = text.lower()
    return any(w in tl for w in NEG_WORDS), any(w in tl for w in POS_WORDS)

def _ingredients_in_clause(clause: str, inventory: List[str]) -> List[str]:
    """Return inventory SKUs clearly mentioned in the clause, with a few domain aliases."""
    low = clause.lower()
    hits: List[str] = []
    for inv in inventory:
        if inv in low or inv.replace('_',' ') in low:
            hits.append(inv)

    # Domain aliases:
    # Tomatoes: generic goes to sauce unless cubes/diced mentioned
    if any(tok in low for tok in ("tomato","tomatoes")):
        if "cube" in low or "diced" in low:
            if "tomato_cubes" in inventory and "tomato_cubes" not in hits:
                hits.append("tomato_cubes")
        else:
            if "tomato_sauce" in inventory and "tomato_sauce" not in hits:
                hits.append("tomato_sauce")

    # Flour: snap generic to 00_flour if present
    if "flour" in low and "00_flour" in inventory and "00_flour" not in hits:
        hits.append("00_flour")

    # Mozzarella shorthand
    if "mozzarella" in low and "mozzarella_fior_di_latte" in inventory and "mozzarella_fior_di_latte" not in hits:
        hits.append("mozzarella_fior_di_latte")

    # Eggs generic → egg_yolk if present (common in pasta)
    if ("egg" in low or "eggs" in low) and "egg_yolk" in inventory and "egg_yolk" not in hits:
        hits.append("egg_yolk")

    return hits

def _get_inventory_names() -> List[str]:
    if _HAS_LOAD_NAMES:
        return sorted(load_inventory_names())
    # Fallback: read from CSVs
    menu, ingredients, bom, subs = load_csvs()
    col = "ingredient" if "ingredient" in ingredients.columns else ingredients.columns[0]
    return sorted(
        ingredients[col].astype(str).str.strip().str.lower().unique().tolist()
    )

# ---------------------- Parser ----------------------
def parse_scenario(user_text: str) -> Scenario:
    """
    LLM-first parser (llama3.2, temperature 0.0) + deterministic regex/heuristic
    corrections. Returns a validated Scenario pydantic model.
    """
    ensure_model()
    out = call_ollama(build_prompt(user_text))

    # Extract JSON safely
    first = out.find("{"); last = out.rfind("}")
    if first == -1 or last == -1:
        raise ValueError(f"LLM did not return JSON: {out}")
    data = json.loads(out[first:last+1])

    # Load inventory and prep globals
    inventory = _get_inventory_names()
    text = (user_text or "")
    implies_dec_global, implies_inc_global = _polarity_for_text(text)

    # Snap helper
    def _snap(name: str) -> str:
        n = (name or "").strip().lower()
        if n in inventory:
            return n
        n_u = n.replace(" ", "_")
        for inv in inventory:
            if n_u == inv or n in inv or inv in n:
                return inv
        return n

    # Snap initial LLM fields
    for s in data.get("price_shocks", []):
        s["ingredient"] = _snap(s.get("ingredient", ""))
    for d in data.get("delays", []):
        d["ingredient"] = _snap(d.get("ingredient", ""))

    # De-dupe shocks per ingredient; prefer pct to absolute
    norm_shocks: Dict[str, Dict] = {}
    for s in data.get("price_shocks", []):
        ing = (s.get("ingredient") or "").strip().lower()
        if not ing:
            continue
        pct = s.get("pct"); absd = s.get("absolute_delta")
        if pct is not None:  # pct wins
            absd = None
        prev = norm_shocks.get(ing)
        if prev is None:
            norm_shocks[ing] = {"ingredient": ing, "pct": pct, "absolute_delta": absd}
        else:
            if prev.get("pct") is not None or pct is not None:
                norm_shocks[ing] = {"ingredient": ing, "pct": prev.get("pct", pct), "absolute_delta": None}
            else:
                norm_shocks[ing] = {"ingredient": ing, "pct": None, "absolute_delta": absd}
    data["price_shocks"] = list(norm_shocks.values())

    # Drop LLM-made delays if no delay language
    delay_terms = ("delay","delayed","late","backorder","lead time","lead-time","days","day","shipment","shipments","arrive","arrival","eta")
    if not any(t in text.lower() for t in delay_terms):
        data["delays"] = []

    # -------- Clause-level augmentation/correction --------
    clauses = _split_clauses(text)
    shocks_map: Dict[str, Dict] = {s["ingredient"]: s for s in data.get("price_shocks", [])}
    delays: List[Dict] = list(data.get("delays", []))
    last_mentioned: List[str] = []

    for cl in clauses:
        mentioned_here = _ingredients_in_clause(cl, inventory)
        if mentioned_here:
            last_mentioned = mentioned_here

        pcts_here  = _find_percentages(cl)
        curr_here  = _find_currency_amounts(cl)
        days_here  = _extract_days(cl)
        dec_local, inc_local = _polarity_for_text(cl)

        # local polarity preferred
        implies_dec = dec_local or (implies_dec_global and not inc_local)
        implies_inc = inc_local or (implies_inc_global and not dec_local)

        # Percent shocks
        if pcts_here and mentioned_here:
            pct_val = pcts_here[0]
            if implies_dec and not implies_inc: pct_val = -abs(pct_val)
            elif implies_inc and not implies_dec: pct_val = abs(pct_val)
            for ing in mentioned_here:
                shocks_map[ing] = {"ingredient": ing, "pct": pct_val, "absolute_delta": None}

        # Currency shocks
        if curr_here and mentioned_here:
            absd = curr_here[0]
            if implies_dec and not implies_inc: absd = -abs(absd)
            elif implies_inc and not implies_dec: absd = abs(absd)
            for ing in mentioned_here:
                if ing in shocks_map and shocks_map[ing].get("pct") is not None:
                    continue
                shocks_map[ing] = {"ingredient": ing, "pct": None, "absolute_delta": absd}

        # Delays — apply to mentioned ingredients; if none repeated, use last mentioned
        if days_here:
            dd = int(days_here[0])  # already upper-bound for ranges
            targets = mentioned_here or last_mentioned
            for ing in targets:
                delays.append({"ingredient": ing, "extra_days": dd})

    # Normalize delays (dedupe; keep last)
    norm_delays: Dict[str, int] = {}
    for d in delays:
        ing = _snap(d.get("ingredient",""))
        if not ing:
            continue
        norm_delays[ing] = int(d.get("extra_days", 0))
    data["delays"] = [{"ingredient": k, "extra_days": v} for k,v in norm_delays.items()]

    # Final shocks list (shocks_map may include clause-added items)
    data["price_shocks"] = list(shocks_map.values())

    # -------- Final guardrails --------
    # Only keep shocks for ingredients actually mentioned anywhere
    mentioned_any: Set[str] = set()
    for cl in clauses:
        mentioned_any.update(_ingredients_in_clause(cl, inventory))
    if mentioned_any:
        data["price_shocks"] = [s for s in data.get("price_shocks", []) if s.get("ingredient") in mentioned_any]

    # If no price language at all, drop shocks
    price_terms = ["price","cost","increase","decrease","%","percent","up","down","surge","jump","raise","drop",
                   "factor","x","usd","cheaper","lower","reduced","discount","$"]
    if not any(t in text.lower() for t in price_terms):
        data["price_shocks"] = []

    # Enforce polarity on remaining shocks using global hints
    for s in data.get("price_shocks", []):
        if s.get("pct") is not None:
            v = float(s["pct"])
            if implies_dec_global and not implies_inc_global: s["pct"] = -abs(v)
            elif implies_inc_global and not implies_dec_global: s["pct"] = abs(v)
        if s.get("absolute_delta") is not None:
            v = float(s["absolute_delta"])
            if implies_dec_global and not implies_inc_global: s["absolute_delta"] = -abs(v)
            elif implies_inc_global and not implies_dec_global: s["absolute_delta"] = abs(v)

    # Threshold extraction + defaults
    thr = _find_threshold(text)
    if "assumptions" not in data:
        data["assumptions"] = {"lead_time_threshold_days": thr if thr is not None else 5}
    else:
        if "lead_time_threshold_days" not in data["assumptions"]:
            data["assumptions"]["lead_time_threshold_days"] = thr if thr is not None else 5
        elif thr is not None:
            data["assumptions"]["lead_time_threshold_days"] = thr

    return Scenario.model_validate(data)

# ---------------------- Narrative helper (optional polish) ----------------------
# Enable/disable with ENABLE_NARRATIVE=0/1 (default enabled)
NARRATIVE_ENABLED = os.environ.get("ENABLE_NARRATIVE", "1").lower() not in ("0","false","no")

_NARRATIVE_SYSTEM =  """You are a restaurant-ops analyst.
Produce 3–6 crisp, actionable bullets strictly from DATA.

Rules
- Use ONLY values in DATA; no new math beyond rounding.
- Bullet 1: Monthly COGS → say “rose/fell/was unchanged” correctly; show Pre → Post and signed $Δ.
- Bullets 2–3: Top movers — if any increases, list up to 3 largest increases (dish, $Δ, %Δ). If any decreases, list up to 3 largest decreases (dish, $Δ, %Δ). If a category has zero items, state “No increases observed.” or “No decreases observed.”
- Bullet 4+: Substitutions — each swap “A → B (dish/context), reason.” If none, “No substitutions observed.”
- ≤ 22 words per bullet. One fact per bullet. Plain language. Use $ and % exactly as in DATA.
- Output ONLY bullets, one per line. No headings, labels, or extra text.
- Consistency check: Every number/sign must match DATA tables (Monthly COGS, Dish Costs, Substitution Trace). If any mismatch, prefer DATA.
"""

def build_narrative_notes(
    total_pre: float,
    total_post: float,
    exposures,                 # pandas.DataFrame
    substitution_trace=None,   # list[str] from apply_delays_and_subs
    max_dishes: int = 3,
    max_subs: int = 4,
) -> List[str]:
    """
    Returns 3–6 narrative bullets summarizing totals, biggest movers, and substitutions.
    Uses ONLY data provided; never changes math.
    If ENABLE_NARRATIVE=0, returns [].
    """
    if not NARRATIVE_ENABLED:
        return []

    try:
        # 1) Totals payload
        payload = {
            "totals": {
                "pre_monthly_cogs_usd": round(float(total_pre), 2),
                "post_monthly_cogs_usd": round(float(total_post), 2),
                "delta_usd": round(float(total_post - total_pre), 2),
            },
            "top_increases": [],
            "top_decreases": [],
            "substitutions": {
                "delay_flags": [],
                "applied": [],
            },
        }

        # 2) Top movers (split increases vs decreases)
        if exposures is not None and not exposures.empty:
            exp = exposures.copy()
            exp["abs_delta"] = exp["delta_usd"].abs()

            inc = exp[exp["delta_usd"] > 0].sort_values("delta_usd", ascending=False).head(max_dishes)
            dec = exp[exp["delta_usd"] < 0].sort_values("delta_usd", ascending=True).head(max_dishes)

            payload["top_increases"] = [
                {
                    "dish": str(row["menu_item"]),
                    "delta_usd": round(float(row["delta_usd"]), 4),
                    "delta_pct": round(float(row["delta_pct"] * 100.0), 2),
                    "pre_cost_usd": round(float(row["cost_usd_pre"]), 4),
                    "post_cost_usd": round(float(row["cost_usd_post"]), 4),
                }
                for _, row in inc.iterrows()
            ]

            payload["top_decreases"] = [
                {
                    "dish": str(row["menu_item"]),
                    "delta_usd": round(float(row["delta_usd"]), 4),
                    "delta_pct": round(float(row["delta_pct"] * 100.0), 2),
                    "pre_cost_usd": round(float(row["cost_usd_pre"]), 4),
                    "post_cost_usd": round(float(row["cost_usd_post"]), 4),
                }
                for _, row in dec.iterrows()
            ]

        # 3) Substitutions & delays parsed from trace
        if substitution_trace:
            delays = [ln for ln in substitution_trace if ln.lower().startswith("delay:")]
            subs   = [ln for ln in substitution_trace if ln.lower().startswith("sub:")]
            payload["substitutions"]["delay_flags"] = delays[:max_subs]
            payload["substitutions"]["applied"] = subs[:max_subs]

        # 4) Call LLM for wording only
        prompt = (
            _NARRATIVE_SYSTEM
            + "\nDATA (JSON):\n"
            + json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
            + "\n\nWrite the bullets now:"
        )
        out = _call_ollama_narrative(prompt)
        lines = [ln.lstrip("-• ").strip() for ln in out.splitlines() if ln.strip()]
        # Keep it tight: max 6 bullets
        return lines[:6] if lines else []

    except Exception:
        return []
