"""Lambda entry points, one per step of the state machine."""
from datetime import datetime, timezone

from . import eda, generate_batch, ingest, preprocess
from .storage import get_store

store = get_store()


def _run_id(event):
    return event.get("run_id") or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _step(name, func):
    def handler(event, context):
        event = event or {}
        run_id = _run_id(event)
        result = func(store, run_id)
        return {**event, "run_id": run_id, name: result}
    return handler


generate_handler = _step("generate_batch", generate_batch.run)
ingest_handler = _step("ingest", ingest.run)
preprocess_handler = _step("preprocess", preprocess.run)
eda_handler = _step("eda", eda.run)
