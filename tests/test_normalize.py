
from src.parser_llm import build_prompt
def test_build_prompt_includes_example():
    p = build_prompt("tomatoes up 22%")
    assert "price_shocks" in p and "delays" in p
