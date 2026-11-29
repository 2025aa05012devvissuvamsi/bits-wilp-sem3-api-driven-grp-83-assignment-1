"""Simulates new listings arriving: samples real rows, nudges a few numbers, blanks out some values."""
import numpy as np

from . import config
from .kaggle_source import ensure_raw
from .monitoring import get_logger, put_metrics

log = get_logger(__name__)

JITTER_COLS = ["LotArea", "GrLivArea", "TotalBsmtSF", "1stFlrSF", "GarageArea", "SalePrice"]
NULL_COLS = ["LotFrontage", "MasVnrArea", "GarageYrBlt", "LotArea", "TotalBsmtSF"]
NULL_RATE = 0.08


def make_batch(base, size, rng):
    batch = base.sample(size, replace=True, random_state=int(rng.integers(1_000_000))).reset_index(drop=True)
    for col in JITTER_COLS:
        batch[col] = (batch[col] * rng.normal(1.0, 0.05, size)).round()
    for col in NULL_COLS:
        batch.loc[rng.random(size) < NULL_RATE, col] = np.nan
    return batch


def run(store, run_id):
    downloaded = ensure_raw(store, run_id)
    if not config.SYNTHETIC_ENABLED:
        log.info("synthetic batches switched off", extra={"run_id": run_id})
        return {"rows": 0, "skipped": "disabled", "kaggle_downloaded": downloaded}

    base = store.read_csv(config.RAW_KEY)
    current = store.read_csv(config.CURATED_KEY) if store.exists(config.CURATED_KEY) else base
    if len(current) >= config.MAX_ROWS:
        log.info("dataset at max size, no batch this run", extra={"run_id": run_id, "rows": len(current)})
        return {"rows": 0, "skipped": "max_rows", "kaggle_downloaded": downloaded}

    batch = make_batch(base, config.BATCH_SIZE, np.random.default_rng())
    key = f"{config.INCOMING_PREFIX}batch_{run_id}.csv"
    store.write_csv(key, batch)

    nulls = int(batch[NULL_COLS].isna().sum().sum())
    log.info("synthetic batch written", extra={"run_id": run_id, "key": key, "rows": len(batch), "nulls_added": nulls})
    put_metrics("generate_batch", {"BatchRows": len(batch)})
    return {"rows": len(batch), "key": key, "nulls_added": nulls, "kaggle_downloaded": downloaded}
