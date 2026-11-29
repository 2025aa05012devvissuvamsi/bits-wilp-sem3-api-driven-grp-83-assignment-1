import io
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency
from sklearn.ensemble import RandomForestRegressor

from . import config
from .monitoring import get_logger, put_metrics
from .preprocess import split_columns

log = get_logger(__name__)

QUALITY_COLS = [
    "ExterQual", "ExterCond", "BsmtQual", "BsmtCond", "HeatingQC",
    "KitchenQual", "FireplaceQu", "GarageQual", "GarageCond", "PoolQC",
]
QUALITY_SCALE = {"None": 0, "Po": 1, "Fa": 2, "TA": 3, "Gd": 4, "Ex": 5}
CRAMERS_COLS = ["Neighborhood", "MSZoning", "BldgType", "HouseStyle", "ExterQual", "KitchenQual", "Foundation", "GarageType"]

plt.rcParams.update({"figure.dpi": 110, "axes.spines.top": False, "axes.spines.right": False, "font.size": 9})
BLUE = "#2f6db5"


def correlation_ratio(categories, values):
    """Eta: how much of the spread in a numeric column is explained by a categorical one (0..1)."""
    grand = values.mean()
    groups = values.groupby(categories, observed=True)
    between = (groups.count() * (groups.mean() - grand) ** 2).sum()
    total = ((values - grand) ** 2).sum()
    return float(np.sqrt(between / total)) if total else 0.0


def cramers_v(a, b):
    table = pd.crosstab(a, b)
    if min(table.shape) < 2:
        return 0.0
    chi2 = chi2_contingency(table, correction=False)[0]
    return float(np.sqrt(chi2 / (table.values.sum() * (min(table.shape) - 1))))


def add_bins(df):
    bins = pd.DataFrame(index=df.index)
    bins["PriceBand"] = pd.qcut(df[config.TARGET], 4, labels=["Budget", "Mid", "Upper", "Premium"])
    age = (df["YrSold"] - df["YearBuilt"]).clip(lower=0)
    bins["AgeBand"] = pd.cut(age, [-1, 10, 30, 60, 500], labels=["0-10 yrs", "11-30 yrs", "31-60 yrs", "60+ yrs"])
    bins["SizeBand"] = pd.cut(df["GrLivArea"], [0, 1000, 1500, 2000, 1e6], labels=["<1000", "1000-1500", "1500-2000", "2000+"])
    return bins


def encode(df, categorical):
    out = df.copy()
    ordinal = [c for c in QUALITY_COLS if c in out.columns]
    for col in ordinal:
        out[col] = out[col].map(QUALITY_SCALE).fillna(0).astype(int)
    nominal = [c for c in categorical if c not in ordinal]
    out = pd.get_dummies(out, columns=nominal, dtype=int)
    return out, ordinal, nominal


def feature_importance(encoded, nominal):
    X = encoded.drop(columns=[config.ID_COL, config.TARGET])
    y = np.log1p(encoded[config.TARGET])
    # n_jobs stays at 1, lambda has no /dev/shm for joblib workers
    model = RandomForestRegressor(n_estimators=150, min_samples_leaf=2, random_state=42, n_jobs=1)
    model.fit(X, y)
    imp = pd.Series(model.feature_importances_, index=X.columns).sort_values(ascending=False)

    def source(col):
        return next((n for n in nominal if col.startswith(n + "_")), col)

    grouped = imp.groupby(imp.index.map(source)).sum().sort_values(ascending=False)
    return imp, grouped, float(model.score(X, y))


# charts

def _png(fig):
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def hist(series, title, xlabel):
    fig, ax = plt.subplots(figsize=(6, 3.6))
    ax.hist(series, bins=40, color=BLUE, edgecolor="white")
    ax.axvline(series.median(), color="#c0392b", ls="--", lw=1, label=f"median {series.median():,.0f}")
    ax.set(title=title, xlabel=xlabel, ylabel="houses")
    ax.legend(frameon=False)
    return _png(fig)


def bar_counts(series, title, top=None):
    counts = series.value_counts()
    if top:
        counts = counts.head(top)
    else:
        counts = counts.sort_index()
    fig, ax = plt.subplots(figsize=(6, 3.6))
    ax.bar(counts.index.astype(str), counts.values, color=BLUE)
    ax.set(title=title, ylabel="houses")
    ax.tick_params(axis="x", rotation=45 if top else 0)
    return _png(fig)


def heatmap(matrix, title, fmt="{:.2f}", cmap="RdBu_r", vmin=-1, vmax=1):
    n = len(matrix)
    fig, ax = plt.subplots(figsize=(1 + 0.6 * n, 0.6 + 0.55 * n))
    im = ax.imshow(matrix.values, cmap=cmap, vmin=vmin, vmax=vmax)
    ax.set_xticks(range(n), matrix.columns, rotation=60, ha="right")
    ax.set_yticks(range(n), matrix.index)
    for i in range(n):
        for j in range(n):
            val = matrix.values[i, j]
            ax.text(j, i, fmt.format(val), ha="center", va="center", fontsize=7,
                    color="white" if abs(val) > 0.6 else "black")
    ax.set_title(title)
    ax.spines[:].set_visible(False)
    fig.colorbar(im, ax=ax, shrink=0.8)
    return _png(fig)


def scatter(df, x, y, title):
    fig, ax = plt.subplots(figsize=(6, 3.8))
    ax.scatter(df[x], df[y], s=8, alpha=0.45, color=BLUE)
    slope, intercept = np.polyfit(df[x], df[y], 1)
    xs = np.linspace(df[x].min(), df[x].max(), 50)
    ax.plot(xs, slope * xs + intercept, color="#c0392b", lw=1.2)
    ax.set(title=title, xlabel=x, ylabel=y)
    return _png(fig)


def boxplot(df, by, value, title, order=None, rotate=False):
    if order is None:
        order = df.groupby(by, observed=True)[value].median().sort_values().index
    data = [df.loc[df[by] == level, value] for level in order]
    fig, ax = plt.subplots(figsize=(8 if rotate else 6, 3.8))
    ax.boxplot(data, tick_labels=[str(o) for o in order], showfliers=False,
               patch_artist=True, boxprops={"facecolor": "#cfe0f5"}, medianprops={"color": "#c0392b"})
    ax.set(title=title, xlabel=by, ylabel=value)
    if rotate:
        ax.tick_params(axis="x", rotation=60)
    return _png(fig)


def barh(series, title, xlabel):
    series = series.sort_values()
    fig, ax = plt.subplots(figsize=(6, 0.8 + 0.28 * len(series)))
    ax.barh(series.index, series.values, color=BLUE)
    ax.set(title=title, xlabel=xlabel)
    return _png(fig)


def stacked_bands(bins):
    table = pd.crosstab(bins["AgeBand"], bins["PriceBand"], normalize="index") * 100
    fig, ax = plt.subplots(figsize=(6, 3.6))
    left = np.zeros(len(table))
    colors = ["#cfe0f5", "#8fb6e3", "#4f86c6", "#1f4f8f"]
    for band, color in zip(table.columns, colors):
        ax.barh(table.index.astype(str), table[band], left=left, color=color, label=band)
        left += table[band].values
    ax.set(title="Price band mix by house age", xlabel="% of houses in age band")
    ax.legend(title="price band", frameon=False, bbox_to_anchor=(1, 1))
    return _png(fig)


def run(store, run_id):
    df = store.read_csv(config.CLEAN_KEY)
    df[config.NUMERIC_CODES] = df[config.NUMERIC_CODES].astype(str)
    numeric, categorical = split_columns(df)
    target = df[config.TARGET]

    # numeric vs numeric
    corr = df[numeric].corr(method="pearson")
    price_corr = corr[config.TARGET].drop(config.TARGET).sort_values(key=abs, ascending=False)
    top_numeric = [config.TARGET, *price_corr.index[:11]]
    pairs = corr.where(np.triu(np.ones(corr.shape, dtype=bool), k=1)).stack()
    strongest_pairs = pairs[pairs.abs().sort_values(ascending=False).index].head(8)
    log.info("pearson correlation with price", extra={"run_id": run_id, "top": price_corr.head(8).round(3).to_dict()})

    # categorical vs numeric (price)
    eta = pd.Series({c: correlation_ratio(df[c], target) for c in categorical}).sort_values(ascending=False)
    log.info("correlation ratio vs price", extra={"run_id": run_id, "top": eta.head(8).round(3).to_dict()})

    # categorical vs categorical
    cols = [c for c in CRAMERS_COLS if c in df.columns]
    cramers = pd.DataFrame([[cramers_v(df[a], df[b]) for b in cols] for a in cols], index=cols, columns=cols)
    cramers_pairs = cramers.where(np.triu(np.ones(cramers.shape, dtype=bool), k=1)).stack().sort_values(ascending=False)
    log.info("cramer's v between categoricals", extra={
        "run_id": run_id, "top": {f"{a}~{b}": round(v, 3) for (a, b), v in cramers_pairs.head(5).items()},
    })

    bins = add_bins(df)
    band_counts = {c: bins[c].value_counts().sort_index().to_dict() for c in bins.columns}
    price_by_age = df.groupby(bins["AgeBand"], observed=True)[config.TARGET].median().round(0)
    log.info("binning done", extra={"run_id": run_id, "counts": {k: {str(a): b for a, b in v.items()} for k, v in band_counts.items()}})

    encoded, ordinal, nominal = encode(df, categorical)
    log.info("encoding done", extra={
        "run_id": run_id, "ordinal_cols": len(ordinal), "one_hot_cols": len(nominal),
        "shape_before": list(df.shape), "shape_after": list(encoded.shape),
    })

    imp, grouped, r2 = feature_importance(encoded, nominal)
    log.info("feature importance (random forest)", extra={
        "run_id": run_id, "top": grouped.head(8).round(4).to_dict(), "train_r2": round(r2, 3),
    })

    charts = {
        "uni_saleprice.png": hist(target, "Sale price distribution", "SalePrice"),
        "uni_grlivarea.png": hist(df["GrLivArea"], "Above-ground living area", "GrLivArea (sq ft)"),
        "uni_overallqual.png": bar_counts(df["OverallQual"], "Overall quality rating"),
        "uni_neighborhood.png": bar_counts(df["Neighborhood"], "Top 15 neighbourhoods by listings", top=15),
        "bi_corr_heatmap.png": heatmap(corr.loc[top_numeric, top_numeric], "Pearson correlation, top features vs price"),
        "bi_grlivarea_price.png": scatter(df, "GrLivArea", config.TARGET, "Living area vs sale price"),
        "bi_overallqual_price.png": boxplot(df, "OverallQual", config.TARGET, "Sale price by overall quality",
                                            order=sorted(df["OverallQual"].unique())),
        "bi_neighborhood_price.png": boxplot(df, "Neighborhood", config.TARGET, "Sale price by neighbourhood", rotate=True),
        "bi_eta_categorical.png": barh(eta.head(15), "Categorical features vs price (correlation ratio)", "eta"),
        "bi_cramers_v.png": heatmap(cramers, "Cramer's V between categorical features", cmap="Blues", vmin=0, vmax=1),
        "bin_age_price.png": boxplot(df.assign(AgeBand=bins["AgeBand"]), "AgeBand", config.TARGET,
                                     "Sale price by age band", order=list(bins["AgeBand"].cat.categories)),
        "bin_price_mix.png": stacked_bands(bins),
        "feature_importance.png": barh(grouped.head(15), "Feature importance (random forest, grouped)", "importance"),
    }
    prefix = f"{config.REPORTS_PREFIX}{run_id}/"
    for name, png in charts.items():
        store.write_bytes(prefix + "charts/" + name, png, "image/png")
    log.info("charts saved", extra={"run_id": run_id, "count": len(charts), "prefix": prefix + "charts/"})

    report = {
        "run_id": run_id,
        "rows": len(df),
        "pearson_with_price": price_corr.head(15).round(4).to_dict(),
        "strongest_numeric_pairs": {f"{a} ~ {b}": round(v, 4) for (a, b), v in strongest_pairs.items()},
        "correlation_ratio_with_price": eta.head(15).round(4).to_dict(),
        "cramers_v": cramers.round(3).to_dict(),
        "bins": {k: {str(a): int(b) for a, b in v.items()} for k, v in band_counts.items()},
        "median_price_by_age_band": {str(k): v for k, v in price_by_age.items()},
        "encoding": {
            "ordinal": ordinal, "one_hot": nominal,
            "shape_before": list(df.shape), "shape_after": list(encoded.shape),
        },
        "feature_importance": grouped.head(20).round(4).to_dict(),
        "feature_importance_raw": imp.head(20).round(4).to_dict(),
        "model_train_r2": round(r2, 4),
        "charts": [prefix + "charts/" + name for name in charts],
    }
    store.write_json(prefix + "eda.json", report)
    store.write_json(config.LATEST_KEY, {
        "run_id": run_id, "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rows": len(df),
    })

    put_metrics("eda", {"ChartsWritten": len(charts), "EncodedColumns": encoded.shape[1]})
    return {"rows": len(df), "charts": len(charts), "top_feature": grouped.index[0]}
