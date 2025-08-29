from __future__ import annotations
import pandas as pd
from typing import Tuple
from .models import Scenario
from .io_utils import load_csvs

# Default monthly sales mix (units sold)
DEFAULT_MONTHLY_SALES = {
    "pinsa": 220,
    "pasta": 260,
    "salad": 180,
}

def dish_costs(ingredients: pd.DataFrame, bom: pd.DataFrame) -> pd.DataFrame:
    merged = bom.merge(ingredients, how="left", on="ingredient")
    merged["line_cost"] = merged["qty"] * merged["unit_cost_usd"]
    dish = (merged.groupby("menu_item", as_index=False)["line_cost"].sum()
                   .rename(columns={"line_cost": "cost_usd"}))
    return dish

def apply_shocks(ingredients: pd.DataFrame, scenario: Scenario) -> pd.DataFrame:
    ing = ingredients.copy()
    for shock in scenario.price_shocks:
        mask = ing["ingredient"] == shock.ingredient
        if not mask.any():
            continue
        if shock.pct is not None:
            factor = 1.0 + (shock.pct / 100.0 if shock.pct > 1.0 else shock.pct)  # allow 0.22 or 22
            ing.loc[mask, "unit_cost_usd"] *= factor
        elif shock.absolute_delta is not None:
            # Interpret between 0 and 3 as multiplicative factor, else additive USD
            if 0 < shock.absolute_delta <= 3:
                ing.loc[mask, "unit_cost_usd"] *= shock.absolute_delta
            else:
                ing.loc[mask, "unit_cost_usd"] += shock.absolute_delta
    return ing

def monthly_cogs(menu: pd.DataFrame, dish_cost: pd.DataFrame) -> Tuple[float, pd.DataFrame]:
    merged = menu[["menu_item","category","price_usd"]].merge(dish_cost, on="menu_item", how="left")
    merged["units"] = merged["category"].map(DEFAULT_MONTHLY_SALES).fillna(200).astype(int)
    merged["monthly_cost"] = merged["units"] * merged["cost_usd"]
    total = float(merged["monthly_cost"].sum())
    return total, merged

def rank_exposure(pre: pd.DataFrame, post: pd.DataFrame) -> pd.DataFrame:
    merged = pre[["menu_item","cost_usd"]].merge(post[["menu_item","cost_usd"]], on="menu_item", suffixes=("_pre","_post"))
    merged["delta_usd"] = merged["cost_usd_post"] - merged["cost_usd_pre"]
    merged["delta_pct"] = (merged["delta_usd"] / merged["cost_usd_pre"]).fillna(0)
    return merged.sort_values("delta_usd", ascending=False).reset_index(drop=True)
