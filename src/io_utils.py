from __future__ import annotations
import pandas as pd
from pathlib import Path
from typing import Tuple

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

def _first_existing(df: pd.DataFrame, candidates):
    for c in candidates:
        if c in df.columns:
            return c
    raise KeyError(f"None of the candidate columns found: {candidates} in {list(df.columns)}")

def load_inventory_names(base: Path | None = None):
    """
    Return a set of normalized inventory ingredient names from ingredients.csv,
    used by the parser to snap free-text ingredient names to known SKUs.
    """
    base_dir = base if base else DATA_DIR
    ing = pd.read_csv(base_dir / "ingredients.csv")
    name_col = "ingredient" if "ingredient" in ing.columns else _first_existing(ing, ["name", "item"])
    return set(ing[name_col].astype(str).str.strip().str.lower().unique())

def load_csvs(base: Path | None = None) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    base_dir = base if base else DATA_DIR
    menu = pd.read_csv(base_dir / "menu.csv")
    ingredients = pd.read_csv(base_dir / "ingredients.csv")
    bom = pd.read_csv(base_dir / "menu_bom.csv")
    subs = pd.read_csv(base_dir / "substitutions.csv")

    # Normalize strings
    for df in [menu, ingredients, bom, subs]:
        for c in df.select_dtypes(include="object").columns:
            df[c] = df[c].astype(str).str.strip()

    # Map ingredients cost column
    cost_col = _first_existing(ingredients, ["unit_cost_usd", "base_cost_per_unit_usd", "cost_usd", "unit_price_usd", "price_usd"])
    ingredients = ingredients.rename(columns={cost_col: "unit_cost_usd"})

    # Ensure required columns exist
    if "ingredient" not in ingredients.columns:
        ing_name_col = _first_existing(ingredients, ["ingredient", "name", "item"])
        ingredients = ingredients.rename(columns={ing_name_col: "ingredient"})
    if "lead_time_days" not in ingredients.columns:
        ingredients["lead_time_days"] = 0  # default if missing

    # Map BOM columns
    if "menu_item" not in bom.columns:
        mi_col = _first_existing(bom, ["menu_item", "dish", "item"])
        bom = bom.rename(columns={mi_col: "menu_item"})
    if "ingredient" not in bom.columns:
        b_ing = _first_existing(bom, ["ingredient", "component"])
        bom = bom.rename(columns={b_ing: "ingredient"})
    if "qty" not in bom.columns:
        q_col = _first_existing(bom, ["qty", "quantity", "amount"])
        bom = bom.rename(columns={q_col: "qty"})

    # Map substitutions to canonical names
    # Canonical: from_ingredient, to_ingredient, context, rationale
    if {"from_ingredient", "to_ingredient"}.issubset(set(subs.columns)):
        subs2 = subs.rename(columns={"from_ingredient": "from_ingredient", "to_ingredient": "to_ingredient"})
    else:
        # Common alt schema: ingredient, substitute, context, allowed, rationale
        f_col = _first_existing(subs, ["from_ingredient", "ingredient", "from"])
        t_col = _first_existing(subs, ["to_ingredient", "substitute", "to"])
        subs2 = subs.rename(columns={f_col: "from_ingredient", t_col: "to_ingredient"})
        if "allowed" in subs2.columns:
            mask = subs2["allowed"].astype(str).str.lower().isin(["1", "true", "yes", "y", "allowed"])
            subs2 = subs2[mask].copy()
    if "context" not in subs2.columns:
        subs2["context"] = ""  # wildcard
    if "rationale" not in subs2.columns:
        subs2["rationale"] = ""
    subs = subs2

    # Lowercase for matching
    for df in [menu, ingredients, bom, subs]:
        for c in df.select_dtypes(include="object").columns:
            df[c] = df[c].str.lower()

    # Types
    ingredients["lead_time_days"] = pd.to_numeric(ingredients["lead_time_days"], errors="coerce").fillna(0).astype(int)
    ingredients["unit_cost_usd"] = pd.to_numeric(ingredients["unit_cost_usd"], errors="coerce").fillna(0.0)
    bom["qty"] = pd.to_numeric(bom["qty"], errors="coerce").fillna(0.0)
    if "price_usd" in menu.columns:
        menu["price_usd"] = pd.to_numeric(menu["price_usd"], errors="coerce").fillna(0.0)

    return menu, ingredients, bom, subs
