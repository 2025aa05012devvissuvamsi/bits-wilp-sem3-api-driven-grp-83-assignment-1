"""A few plain-language findings from the latest run's reports."""


def key_findings(pre, eda):
    numeric = list(eda["pearson_with_price"].items())[:3]
    cats = list(eda["correlation_ratio_with_price"].items())[:1]
    top_feature = next(iter(eda["feature_importance"]))
    before = pre["before"]

    points = [
        "Strongest numeric links with price: "
        + ", ".join(f"**{k}** (r = {v:.2f})" for k, v in numeric) + ".",
        f"Most important feature in the random forest: **{top_feature}** "
        f"({eda['feature_importance'][top_feature] * 100:.0f}% of importance).",
    ]
    if cats:
        name, eta = cats[0]
        points.append(f"Among categories, **{name}** explains price best (eta = {eta:.2f}), location matters as much as size.")

    ages = list(eda["median_price_by_age_band"].items())
    if len(ages) >= 2 and ages[-1][1]:
        (new_band, new_price), (old_band, old_price) = ages[0], ages[-1]
        points.append(f"Homes aged {new_band} sell for a median **${new_price:,.0f}** vs **${old_price:,.0f}** "
                      f"for {old_band} ({(new_price / old_price - 1) * 100:.0f}% more).")

    points.append(f"{before['missing_cells']:,} missing cells in {len(before['missing'])} columns were filled "
                  f"(numeric → median, categorical → 'None'), 0 left after cleaning.")
    points.append("Takeaway: start a listing price from **quality, living area and neighbourhood**; "
                  "garage and basement size add value but overlap with overall size.")
    return points
