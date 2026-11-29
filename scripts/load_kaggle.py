"""Download train.csv from the Kaggle house prices competition and upload it as raw/train.csv.

Needs a Kaggle token (KAGGLE_API_TOKEN or ~/.kaggle/kaggle.json) and the competition rules accepted.

    python scripts/load_kaggle.py --bucket <data-bucket>
    python scripts/load_kaggle.py --local data       # just save it locally
"""
import argparse
import tempfile
import zipfile
from pathlib import Path

COMPETITION = "house-prices-advanced-regression-techniques"
FILE = "train.csv"
RAW_KEY = "raw/train.csv"


def download(folder):
    from kaggle.api.kaggle_api_extended import KaggleApi

    api = KaggleApi()
    api.authenticate()
    api.competition_download_file(COMPETITION, FILE, path=str(folder), force=True, quiet=False)

    for zipped in folder.glob("*.zip"):
        with zipfile.ZipFile(zipped) as zf:
            zf.extractall(folder)
    path = folder / FILE
    if not path.exists():
        raise FileNotFoundError(f"{FILE} not found after download, got: {[p.name for p in folder.iterdir()]}")
    return path


def main():
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--bucket")
    target.add_argument("--local", type=Path)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        path = download(Path(tmp))
        rows = sum(1 for _ in path.open(encoding="utf-8")) - 1
        print(f"downloaded {FILE}: {rows} rows, {path.stat().st_size / 1024:.0f} KB")

        if args.local:
            args.local.mkdir(parents=True, exist_ok=True)
            (args.local / FILE).write_bytes(path.read_bytes())
            print(f"saved to {args.local / FILE}")
        else:
            import boto3

            boto3.client("s3").upload_file(str(path), args.bucket, RAW_KEY, ExtraArgs={"ContentType": "text/csv"})
            print(f"uploaded to s3://{args.bucket}/{RAW_KEY}")


if __name__ == "__main__":
    main()
