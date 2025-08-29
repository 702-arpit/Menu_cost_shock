
from __future__ import annotations
from tabulate import tabulate
import pandas as pd

def fmt_table(df: pd.DataFrame, headers=True) -> str:
    return tabulate(df, headers="keys" if headers else (), tablefmt="github", floatfmt=".4f")
