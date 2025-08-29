
from __future__ import annotations
import pandas as pd
from typing import List, Tuple
from .models import Scenario

def apply_delays_and_subs(menu: pd.DataFrame, ingredients: pd.DataFrame, bom: pd.DataFrame, subs: pd.DataFrame, scenario: Scenario):
    """
    If ingredient delay pushes lead time over threshold, attempt allowed substitution by context.
    Matching priority:
      1) subs.context == menu.category
      2) subs.context == bom.context (if exists)
      3) subs.context in ["", "*"] (wildcard)
    Returns updated bom, trace list.
    """
    trace = []
    thr = scenario.assumptions.lead_time_threshold_days
    ing = ingredients.set_index("ingredient", drop=False)
    delayed_ings = set()
    for d in scenario.delays:
        if d.ingredient in ing.index:
            eff = int(ing.loc[d.ingredient, "lead_time_days"]) + int(d.extra_days)
            if eff > thr:
                delayed_ings.add(d.ingredient)
                trace.append(f"Delay: '{d.ingredient}' effective lead time {eff}d exceeds threshold {thr}d → substitution allowed.")
            else:
                trace.append(f"Delay: '{d.ingredient}' effective lead time {eff}d within threshold {thr}d → no substitution.")
        else:
            trace.append(f"Delay: '{d.ingredient}' not in ingredients.csv → ignored.")

    if not delayed_ings:
        return bom.copy(), trace

    # Contexts
    menu_ctx = menu.set_index("menu_item")["category"].to_dict() if "category" in menu.columns else {}
    bom_ctx_exists = "context" in bom.columns

    # Filter rules for delayed ingredients
    rules = subs[subs["from_ingredient"].isin(delayed_ings)].copy()
    if rules.empty:
        trace.append("No applicable substitution rules found for delayed ingredients.")
        return bom.copy(), trace

    new_bom = bom.copy()
    applied = 0
    for i, row in new_bom.iterrows():
        mi = row["menu_item"]
        ing_name = row["ingredient"]
        mctx = menu_ctx.get(mi, "")
        bctx = row.get("context", "") if bom_ctx_exists else ""

        # find rule
        candidates = rules[rules["from_ingredient"] == ing_name]
        if candidates.empty:
            continue
        # Priority: menu category, bom context, wildcard
        chosen = None
        for ctx in [mctx, bctx, "", "*"]:
            match = candidates[candidates["context"] == ctx]
            if not match.empty:
                chosen = match.iloc[0]
                break
        if chosen is not None:
            to_ing = chosen["to_ingredient"]
            rationale = chosen.get("rationale", "")
            new_bom.at[i, "ingredient"] = to_ing
            applied += 1
            ctx_used = chosen["context"] if chosen["context"] else "wildcard"
            trace.append(f"Sub: {ing_name} → {to_ing} for '{mi}' (ctx={ctx_used}). Rationale: {rationale}")

    if applied == 0:
        trace.append("No substitutions applied after evaluating rules and contexts.")
    return new_bom, trace
