
import pandas as pd
from src.cost_engine import dish_costs

def test_dish_costs_basic():
    ingredients = pd.DataFrame([
        {"ingredient":"a","unit_cost_usd":1.0},
        {"ingredient":"b","unit_cost_usd":2.0},
    ])
    bom = pd.DataFrame([
        {"menu_item":"x","ingredient":"a","qty":2},
        {"menu_item":"x","ingredient":"b","qty":1},
    ])
    dish = dish_costs(ingredients, bom)
    assert float(dish.iloc[0]["cost_usd"]) == 2*1.0 + 1*2.0
