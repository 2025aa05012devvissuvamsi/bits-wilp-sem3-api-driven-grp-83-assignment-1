"""Pulls the Kaggle training file into raw/ the first time the pipeline runs in a fresh account."""
import os
import tempfile
import zipfile
from pathlib import Path

from . import config
from .monitoring import get_logger

log = get_logger(__name__)

COMPETITION = "house-prices-advanced-regression-techniques"
FILE = "train.csv"


def download_train(folder):
    # importing the kaggle package authenticates straight away, so keep it local
    from kaggle.api.kaggle_api_extended import KaggleApi

    api = KaggleApi()
    api.authenticate()
    api.competition_download_file(COMPETITION, FILE, path=str(folder), force=True, quiet=True)
    for zipped in folder.glob("*.zip"):
        with zipfile.ZipFile(zipped) as zf:
            zf.extractall(folder)
    path = folder / FILE
    if not path.exists():
        raise FileNotFoundError(f"{FILE} not found after download, got: {[p.name for p in folder.iterdir()]}")
    return path


def ensure_raw(store, run_id):
    """Download train.csv from Kaggle if raw/ is empty. Returns True when it had to download."""
    if store.exists(config.RAW_KEY):
        return False

    has_token = os.getenv("KAGGLE_API_TOKEN") or (Path.home() / ".kaggle" / "kaggle.json").exists()
    if not has_token:
        raise RuntimeError(
            f"{config.RAW_KEY} is missing and no Kaggle token is set. "
            "Redeploy with --parameter-overrides KaggleApiToken=<token>, or run scripts/load_kaggle.py."
        )

    log.info("raw data missing, downloading from kaggle", extra={"run_id": run_id, "competition": COMPETITION})
    with tempfile.TemporaryDirectory() as tmp:
        path = download_train(Path(tmp))
        data = path.read_bytes()
    store.write_bytes(config.RAW_KEY, data, "text/csv")
    rows = data.count(b"\n") - 1
    log.info("kaggle data saved", extra={"run_id": run_id, "key": config.RAW_KEY, "rows": rows, "kb": len(data) // 1024})
    return True
