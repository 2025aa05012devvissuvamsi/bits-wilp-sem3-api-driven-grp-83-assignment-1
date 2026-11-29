from sklearn.preprocessing import MinMaxScaler

from . import config
from .monitoring import get_logger, put_metrics

log = get_logger(__name__)


def split_columns(df):
    skip = {config.ID_COL, *config.NUMERIC_CODES}
    numeric = [c for c in df.select_dtypes(include="number").columns if c not in skip]
    categorical = [c for c in df.columns if c not in numeric and c != config.ID_COL]
    return numeric, categorical


def profile(df):
    numeric, categorical = split_columns(df)
    missing = df.isna().sum()
    missing = missing[missing > 0].sort_values(ascending=False)
    cat_summary = df[categorical].astype("string").describe().T
    return {
        "rows": len(df),
        "columns": df.shape[1],
        "numeric_columns": len(numeric),
        "categorical_columns": len(categorical),
        "dtype_counts": df.dtypes.astype(str).value_counts().to_dict(),
        "dtypes": df.dtypes.astype(str).to_dict(),
        "numeric_summary": df[numeric].describe().T.round(2).to_dict(orient="index"),
        "categorical_summary": cat_summary[["count", "unique", "top", "freq"]].to_dict(orient="index"),
        "missing": {col: {"count": int(n), "pct": round(100 * n / len(df), 2)} for col, n in missing.items()},
        "missing_cells": int(missing.sum()),
    }


def impute(df):
    df = df.copy()
    df[config.NUMERIC_CODES] = df[config.NUMERIC_CODES].astype(str)
    numeric, categorical = split_columns(df)

    medians = df[numeric].median()
    gaps = df[numeric].isna().sum()
    gaps = gaps[gaps > 0]
    df[numeric] = df[numeric].fillna(medians)

    # for this dataset a blank category mostly means the thing doesn't exist (no pool, no garage...)
    cat_gaps = df[categorical].isna().sum()
    df[categorical] = df[categorical].fillna("None")

    numeric_imputed = {col: {"filled": int(n), "median": float(medians[col])} for col, n in gaps.items()}
    return df, numeric_imputed, int(cat_gaps.sum())


def normalize(df):
    numeric, _ = split_columns(df)
    features = [c for c in numeric if c != config.TARGET]
    scaled = df.copy()
    scaled[features] = MinMaxScaler().fit_transform(df[features])
    return scaled, features


def run(store, run_id):
    df = store.read_csv(config.CURATED_KEY)
    before = profile(df)
    log.info("dataset loaded", extra={"run_id": run_id, "rows": before["rows"], "columns": before["columns"]})
    log.info("data types", extra={"run_id": run_id, "dtype_counts": before["dtype_counts"]})
    log.info("missing values found", extra={
        "run_id": run_id,
        "missing_cells": before["missing_cells"],
        "columns_with_missing": len(before["missing"]),
        "top_missing": {k: v["count"] for k, v in list(before["missing"].items())[:8]},
    })

    summary = before["numeric_summary"]
    for col in ["SalePrice", "GrLivArea", "LotArea", "OverallQual"]:
        log.info("summary stats", extra={"run_id": run_id, "column": col, **summary[col]})

    clean, numeric_imputed, cat_filled = impute(df)
    log.info("numeric columns imputed with median", extra={"run_id": run_id, "imputed": numeric_imputed})
    log.info("categorical blanks set to 'None'", extra={"run_id": run_id, "cells": cat_filled})

    left = int(clean.isna().sum().sum())
    if left:
        raise ValueError(f"{left} missing values left after imputation")

    scaled, scaled_cols = normalize(clean)
    log.info("min-max scaling applied", extra={"run_id": run_id, "columns_scaled": len(scaled_cols)})

    store.write_csv(config.CLEAN_KEY, clean)
    store.write_csv(config.SCALED_KEY, scaled)

    numeric_filled = sum(v["filled"] for v in numeric_imputed.values())
    report = {
        "run_id": run_id,
        "before": before,
        "imputation": {"numeric": numeric_imputed, "categorical_cells_filled": cat_filled},
        "missing_after": left,
        "scaling": {"method": "min-max", "columns": scaled_cols},
        "scaled_preview": scaled[scaled_cols[:8]].describe().T[["min", "max", "mean"]].round(3).to_dict(orient="index"),
    }
    store.write_json(f"{config.REPORTS_PREFIX}{run_id}/preprocess.json", report)

    put_metrics("preprocess", {
        "RowsProcessed": len(df),
        "MissingCells": before["missing_cells"],
        "NumericCellsImputed": numeric_filled,
    })
    return {"rows": len(df), "missing_cells": before["missing_cells"], "numeric_cells_imputed": numeric_filled}
