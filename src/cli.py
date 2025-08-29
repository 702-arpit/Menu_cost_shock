# src/cli.py
from __future__ import annotations
import argparse, json

import pandas as pd  # for USDA summary table

from .io_utils import load_csvs
from .parser_llm import parse_scenario, ensure_model, build_narrative_notes
from .cost_engine import dish_costs, apply_shocks, monthly_cogs, rank_exposure
from .substitution_engine import apply_delays_and_subs
from .explain import fmt_table
from .models import Scenario


def _get_ing(x):
    """Return ingredient name from a Pydantic model or dict; None otherwise."""
    if hasattr(x, "ingredient"):
        return x.ingredient
    if isinstance(x, dict):
        return x.get("ingredient")
    return None


def _ingredients_from_scn(scn: Scenario):
    vals = []
    for lst in [getattr(scn, "price_shocks", []) or [], getattr(scn, "delays", []) or []]:
        for item in lst:
            ing = _get_ing(item)
            if ing:
                vals.append(ing)
    return sorted(set(vals))


def main():
    p = argparse.ArgumentParser(
        description="Menu Cost Shock & Substitution Chatbot (Ollama llama3.2 only)"
    )
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--scenario", type=str, help="Free-text scenario")
    g.add_argument("--json", type=str, help="Structured JSON scenario")
    p.add_argument(
        "--no-narrative",
        action="store_true",
        help="Disable narrative summary bullets (LLM wording only; no math).",
    )
    # ✅ USDA is optional/opt-in
    p.add_argument(
        "--usda",
        action="store_true",
        help="Use USDA AMS market context: print context AND replace scenario price shocks with AMS 30d trend %%.",
    )

    args = p.parse_args()

    ensure_model()
    menu, ingredients, bom, subs = load_csvs()

    # Parse scenario (LLM or provided JSON)
    if args.json:
        data = json.loads(args.json)
        scenario = Scenario.model_validate(data)
    else:
        scenario = parse_scenario(args.scenario)

    # === Optionally fetch USDA context and build a trend-driven scenario ===
    usda_ctx_by_ing = {}
    scenario_for_math = scenario
    if args.usda:
        try:
            # Lazy import so normal runs never touch this module
            from .market_context import get_market_context

            impacted_ings = _ingredients_from_scn(scenario)

            # Pull market context for all impacted ingredients
            for ing in impacted_ings:
                try:
                    usda_ctx_by_ing[ing] = get_market_context(ing)
                except Exception as e:
                    usda_ctx_by_ing[ing] = {"error": str(e)}

            # Build a new scenario with shocks replaced by AMS 30d trend % where available
            new_shocks = []
            for it in (scenario.price_shocks or []):
                ing = _get_ing(it)
                ctx = usda_ctx_by_ing.get(ing) or {}
                trend = ctx.get("trend_pct_vs_prev_30d") if isinstance(ctx, dict) else None
                if isinstance(trend, (int, float)):
                    new_shocks.append({"ingredient": ing, "pct": float(trend), "absolute_delta": None})
                else:
                    # fallback to original shock if no AMS trend
                    if hasattr(it, "model_dump"):
                        new_shocks.append(it.model_dump())
                    elif isinstance(it, dict):
                        new_shocks.append(it)
                    else:
                        new_shocks.append({
                            "ingredient": ing,
                            "pct": getattr(it, "pct", None),
                            "absolute_delta": getattr(it, "absolute_delta", None),
                        })

            scenario_for_math = Scenario.model_validate({
                "price_shocks": new_shocks,
                "delays": [
                    (d.model_dump() if hasattr(d, "model_dump") else d)
                    for d in (scenario.delays or [])
                ],
                "assumptions": getattr(scenario, "assumptions", None),
            })

        except Exception as e:
            print("\n(USDA disabled due to error:", e, ")")
            # keep scenario_for_math = scenario and continue

    # Show the scenario we’ll actually use for math
    print("=== Scenario Parsed ===")
    print(json.dumps(scenario_for_math.model_dump(), indent=2))

    # Deterministic cost math (uses scenario_for_math)
    pre_dish = dish_costs(ingredients, bom)
    shocked_ingredients = apply_shocks(ingredients, scenario_for_math)
    new_bom, trace = apply_delays_and_subs(menu, shocked_ingredients, bom, subs, scenario_for_math)
    post_dish = dish_costs(shocked_ingredients, new_bom)

    # Dish deltas
    print("\n=== Dish Costs (Pre vs Post) ===")
    joined = pre_dish.merge(post_dish, on="menu_item", suffixes=("_pre", "_post"))
    joined["Δ USD"] = joined["cost_usd_post"] - joined["cost_usd_pre"]
    joined["Δ %"] = (joined["Δ USD"] / joined["cost_usd_pre"]).fillna(0.0).map(lambda x: f"{x*100:.1f}%")
    print(
        fmt_table(
            joined.rename(
                columns={
                    "menu_item": "dish",
                    "cost_usd_pre": "pre_cost",
                    "cost_usd_post": "post_cost",
                }
            )
        )
    )

    # Monthly COGS
    total_pre, monthly_pre = monthly_cogs(menu, pre_dish)
    total_post, monthly_post = monthly_cogs(menu, post_dish)
    print("\n=== Monthly COGS ===")
    print(f"Pre: ${total_pre:,.2f}  |  Post: ${total_post:,.2f}  |  Δ ${total_post - total_pre:,.2f}")

    # Exposure
    exposures_full = rank_exposure(pre_dish, post_dish)
    exposures = exposures_full.head(10)
    print("\n=== Top Exposure (Δ USD) ===")
    print(fmt_table(exposures))

    # Substitution trace
    print("\n=== Substitution Trace ===")
    if trace:
        for t in trace:
            print("-", t)
    else:
        print("(none)")

    # Print USDA Market Context only if requested
    if args.usda:
        print("\n=== Market Context (USDA AMS) ===")
        if not usda_ctx_by_ing:
            print("(none)")
        else:
            # Keep the readable bullets
            for ing, ctx in usda_ctx_by_ing.items():
                if not isinstance(ctx, dict):
                    print(f"- {ing}: (no AMS price context found)")
                    continue
                if ctx.get("error"):
                    print(f"- {ing}: error fetching AMS data ({ctx['error']})")
                    continue
                if ctx.get("avg_price_30d") is None:
                    print(f"- {ing}: (no AMS price context found)")
                    continue
                trend = ctx.get("trend_pct_vs_prev_30d")
                trend_txt = f"{trend:.1f}%" if isinstance(trend, (int, float)) else "n/a"
                title = ctx.get("slug_name") or ctx.get("slug_id") or "Unknown report"
                print(f"- {ing}: {ctx.get('commodity') or ing} | {title} (slug {ctx.get('slug_id')})")
                print(f"  30d avg price≈ {ctx['avg_price_30d']:.2f} | trend vs prior 30d: {trend_txt} | n={ctx['observations_30d']}")

            # And add a compact table summary (like your other tables)
            # Determine which shocks actually used AMS trend
            orig_map = {}
            for s in (scenario.price_shocks or []):
                ing = _get_ing(s)
                if ing:
                    orig_map[ing] = {
                        "pct": getattr(s, "pct", None) if hasattr(s, "pct") else (s.get("pct") if isinstance(s, dict) else None),
                        "absolute_delta": getattr(s, "absolute_delta", None) if hasattr(s, "absolute_delta") else (s.get("absolute_delta") if isinstance(s, dict) else None),
                    }
            new_map = {}
            for s in (scenario_for_math.price_shocks or []):
                ing = _get_ing(s)
                if ing:
                    new_map[ing] = {
                        "pct": getattr(s, "pct", None) if hasattr(s, "pct") else (s.get("pct") if isinstance(s, dict) else None),
                        "absolute_delta": getattr(s, "absolute_delta", None) if hasattr(s, "absolute_delta") else (s.get("absolute_delta") if isinstance(s, dict) else None),
                    }

            rows = []
            for ing, ctx in usda_ctx_by_ing.items():
                if not isinstance(ctx, dict) or ctx.get("error") or ctx.get("avg_price_30d") is None:
                    continue
                trend = ctx.get("trend_pct_vs_prev_30d")
                applied = False
                if ing in new_map and isinstance(trend, (int, float)):
                    applied = (new_map[ing].get("pct") is not None) and abs(float(new_map[ing]["pct"]) - float(trend)) < 1e-9
                rows.append({
                    "ingredient": ing,
                    "commodity": ctx.get("commodity") or ing,
                    "report": ctx.get("slug_name") or ctx.get("slug_id"),
                    "avg_price_30d": round(float(ctx["avg_price_30d"]), 2) if ctx.get("avg_price_30d") is not None else None,
                    "trend_pct_30d_vs_prev": round(float(trend), 2) if isinstance(trend, (int, float)) else None,
                    "observations_30d": ctx.get("observations_30d"),
                    "applied_to_shock": "Yes" if applied else "No",
                })

            if rows:
                df_usda = pd.DataFrame(rows, columns=[
                    "ingredient", "commodity", "report", "avg_price_30d",
                    "trend_pct_30d_vs_prev", "observations_30d", "applied_to_shock"
                ])
                print("\n=== USDA Market Context (Table) ===")
                print(fmt_table(df_usda))
            else:
                print("\n=== USDA Market Context (Table) ===")
                print("(none)")

    # Optional narrative (LLM wording; math does not change)
    if not args.no_narrative:
        lines = build_narrative_notes(total_pre, total_post, exposures_full, trace)
        if lines:
            print("\n=== Narrative ===")
            for ln in lines:
                print("-", ln)


if __name__ == "__main__":
    main()
