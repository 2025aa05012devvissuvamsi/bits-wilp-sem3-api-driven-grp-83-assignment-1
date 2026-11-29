import pandas as pd

from . import config
from .kaggle_source import ensure_raw
from .monitoring import get_logger, put_metrics

log = get_logger(__name__)


def validate(df, expected_cols):
    if df.empty:
        return "file has no rows"
    missing = [c for c in expected_cols if c not in df.columns]
    if missing:
        more = f" (+{len(missing) - 5} more)" if len(missing) > 5 else ""
        return f"missing columns: {', '.join(missing[:5])}{more}"
    if not pd.api.types.is_numeric_dtype(df[config.TARGET]):
        return f"{config.TARGET} is not numeric"
    return None


def pending_files(store):
    return [
        key for key in store.list(config.INCOMING_PREFIX)
        if key.endswith(".csv") and not key.startswith(config.INCOMING_DONE_PREFIX)
    ]


def run(store, run_id):
    ensure_raw(store, run_id)
    if store.exists(config.CURATED_KEY):
        curated = store.read_csv(config.CURATED_KEY)
    else:
        curated = store.read_csv(config.RAW_KEY)
        log.info("starting curated dataset from raw kaggle file", extra={"run_id": run_id, "rows": len(curated)})

    expected = list(curated.columns)
    accepted, rejected, frames = [], [], []
    next_id = int(curated[config.ID_COL].max()) + 1

    for key in pending_files(store):
        name = key.rsplit("/", 1)[-1]
        try:
            df = store.read_csv(key)
            problem = validate(df, expected)
        except Exception as exc:
            problem = f"could not read csv: {exc}"

        if problem:
            store.move(key, config.REJECTED_PREFIX + name)
            rejected.append({"file": name, "reason": problem})
            log.warning("file rejected", extra={"run_id": run_id, "file": name, "reason": problem})
            continue

        df = df[expected].copy()
        # ids in incoming files can clash with existing ones, so they get fresh ids here
        df[config.ID_COL] = range(next_id, next_id + len(df))
        next_id += len(df)
        frames.append(df)
        accepted.append({"key": key, "file": name, "rows": len(df)})

    if frames:
        curated = pd.concat([curated, *frames], ignore_index=True)
    store.write_csv(config.CURATED_KEY, curated)

    # only move files once the curated copy is safely written
    for item in accepted:
        store.move(item["key"], config.INCOMING_DONE_PREFIX + item["file"])
        log.info("file ingested", extra={"run_id": run_id, "file": item["file"], "rows": item["rows"]})

    new_rows = sum(item["rows"] for item in accepted)
    log.info("ingest finished", extra={
        "run_id": run_id, "total_rows": len(curated), "new_rows": new_rows,
        "files_accepted": len(accepted), "files_rejected": len(rejected),
    })
    put_metrics("ingest", {
        "TotalRows": len(curated), "NewRows": new_rows,
        "FilesAccepted": len(accepted), "FilesRejected": len(rejected),
    })
    return {
        "total_rows": len(curated),
        "new_rows": new_rows,
        "accepted": [item["file"] for item in accepted],
        "rejected": rejected,
    }
