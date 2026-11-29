"""Run the whole pipeline on this machine against a local folder instead of S3.

    python scripts/run_local.py              # one run
    python scripts/run_local.py --runs 3     # three runs back to back
    python scripts/run_local.py --fresh      # wipe the local store first
"""
import argparse
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pipeline import config, eda, generate_batch, ingest, preprocess  # noqa: E402
from pipeline.storage import LocalStore  # noqa: E402

STEPS = [("generate_batch", generate_batch.run), ("ingest", ingest.run), ("preprocess", preprocess.run), ("eda", eda.run)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=ROOT / "data" / "train.csv", type=Path)
    parser.add_argument("--out", default=ROOT / "out", type=Path)
    parser.add_argument("--runs", default=1, type=int)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()

    if args.fresh and args.out.exists():
        shutil.rmtree(args.out)

    store = LocalStore(args.out)
    if not store.exists(config.RAW_KEY):
        store.write_bytes(config.RAW_KEY, args.data.read_bytes())

    for i in range(args.runs):
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        print(f"\n--- run {i + 1}/{args.runs}  ({run_id}) ---")
        for name, step in STEPS:
            start = time.perf_counter()
            result = step(store, run_id)
            print(f"[{name}] {time.perf_counter() - start:.1f}s  {result}")
        if i < args.runs - 1:
            time.sleep(1.1)  # run ids are per second

    print(f"\noutput in {args.out}")


if __name__ == "__main__":
    main()
