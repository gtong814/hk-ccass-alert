import os
import pandas as pd

p = "data/ggt_universe.csv"
if os.path.exists(p):
    df = pd.read_csv(p, dtype=str)
    col = "code" if "code" in df.columns else df.columns[0]
    codes = [str(c).strip() for c in df[col].dropna().head(500) if str(c).strip()]
    print(" ".join(codes))
