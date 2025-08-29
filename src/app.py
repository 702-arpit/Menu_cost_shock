from __future__ import annotations
from fastapi import FastAPI
from .io_utils import load_csvs
from .parser_llm import parse_scenario, ensure_model, build_narrative_notes
from .cost_engine import dish_costs, apply_shocks, monthly_cogs, rank_exposure
from .substitution_engine import apply_delays_and_subs
from .models import AnalyzeRequest, AnalyzeResponse

app = FastAPI(title="Menu Cost Shock & Substitution Chatbot", version="1.0.0")

@app.post("/api/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest):
    # 1) Parse scenario with LLM (no fallback)
    ensure_model()
    menu, ingredients, bom, subs = load_csvs()
    scenario = parse_scenario(req.scenario)

    # 2) Deterministic math
    pre_dish = dish_costs(ingredients, bom)
    shocked_ingredients = apply_shocks(ingredients, scenario)
    new_bom, trace = apply_delays_and_subs(menu, shocked_ingredients, bom, subs, scenario)
    post_dish = dish_costs(shocked_ingredients, new_bom)

    total_pre, monthly_pre = monthly_cogs(menu, pre_dish)
    total_post, monthly_post = monthly_cogs(menu, post_dish)

    exposures = rank_exposure(pre_dish, post_dish)

    # 3) Tables for API consumers / n8n
    tables = {
        "pre_dish": pre_dish.to_dict(orient="records"),
        "post_dish": post_dish.to_dict(orient="records"),
        "monthly_pre": monthly_pre.to_dict(orient="records"),
        "monthly_post": monthly_post.to_dict(orient="records"),
        "exposures": exposures.to_dict(orient="records"),
    }

    # 4) Notes & narrative (narrative is optional; uses LLM for wording only)
    base_notes = [
        "LLM: Ollama llama3.2 (no fallback) for NL parsing only.",
        "Math is deterministic via pandas merges.",
        "Substitutions applied strictly by substitutions.csv and menu context.",
    ]

    # Build short natural-language bullets (never changes math)
    narrative = build_narrative_notes(total_pre, total_post, exposures, trace)
    if narrative:
        notes = [f"Summary — {line}" for line in narrative] + base_notes
    else:
        notes = base_notes

    return AnalyzeResponse(
        scenario_json=scenario,
        tables=tables,
        trace=trace,
        notes=notes,
    )
