import io

import numpy as np
import pandas as pd

NUMERIC_JITTER = ["LotArea", "GrLivArea", "TotalBsmtSF", "1stFlrSF", "GarageArea", "SalePrice"]
BLANKS = ["LotFrontage", "MasVnrArea"]


def sample_rows(raw, n=20, seed=None):
    """Random but realistic listings: real rows resampled, sizes/prices nudged by ~5%, a few blanks."""
    rng = np.random.default_rng(seed)
    rows = raw.sample(n, replace=True, random_state=int(rng.integers(1_000_000))).reset_index(drop=True)
    for col in NUMERIC_JITTER:
        rows[col] = (rows[col] * rng.normal(1.0, 0.05, n)).round().astype("Int64")
    for col in BLANKS:
        rows.loc[rng.random(n) < 0.1, col] = np.nan
    # ids get reassigned by the pipeline, these are just placeholders
    rows["Id"] = range(1, n + 1)
    return rows


def to_csv(df):
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8")
