import io

import numpy as np
import pandas as pd

NUMERIC_JITTER = ["LotArea", "GrLivArea", "TotalBsmtSF", "1stFlrSF", "GarageArea", "SalePrice"]
BLANKS = ["LotFrontage", "MasVnrArea"]

SAMPLE_TYPES = {
    "similar": "Similar to existing data",
    "shift": "Market shift (price follows living area)",
}


def sample_rows(raw, n=500, kind="similar", seed=None):
    """Random but realistic listings built from real rows.

    similar: sizes and prices nudged by ~5%, same relationships as the Kaggle data.
    shift:   price re-set from living area (price per sq ft + noise), so price follows
             size much more closely and quality matters less. Makes the correlation change visible.
    """
    rng = np.random.default_rng(seed)
    rows = raw.sample(n, replace=True, random_state=int(rng.integers(1_000_000))).reset_index(drop=True)
    for col in NUMERIC_JITTER:
        rows[col] = rows[col] * rng.normal(1.0, 0.05, n)

    if kind == "shift":
        per_sqft = (raw["SalePrice"] / raw["GrLivArea"]).median()
        rows["SalePrice"] = rows["GrLivArea"] * per_sqft * rng.normal(1.0, 0.08, n)

    for col in NUMERIC_JITTER:
        rows[col] = rows[col].round().astype("Int64")
    for col in BLANKS:
        rows.loc[rng.random(n) < 0.1, col] = np.nan
    # ids get reassigned by the pipeline, these are just placeholders
    rows["Id"] = range(1, n + 1)
    return rows


def to_csv(df):
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8")
