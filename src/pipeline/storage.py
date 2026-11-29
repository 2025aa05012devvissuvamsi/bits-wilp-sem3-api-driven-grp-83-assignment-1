import io
import json
import os
import shutil
from pathlib import Path

import pandas as pd


def _to_json(obj):
    if hasattr(obj, "item"):
        return obj.item()
    return str(obj)


class Store:
    """Same interface for S3 and a local folder, so the steps can run in both places."""

    def read_bytes(self, key):
        raise NotImplementedError

    def write_bytes(self, key, data, content_type=None):
        raise NotImplementedError

    def read_csv(self, key):
        return pd.read_csv(io.BytesIO(self.read_bytes(key)))

    def write_csv(self, key, df):
        self.write_bytes(key, df.to_csv(index=False).encode("utf-8"), "text/csv")

    def read_json(self, key):
        return json.loads(self.read_bytes(key))

    def write_json(self, key, data):
        body = json.dumps(data, indent=2, default=_to_json).encode("utf-8")
        self.write_bytes(key, body, "application/json")


class LocalStore(Store):
    def __init__(self, root):
        self.root = Path(root)

    def _path(self, key):
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def exists(self, key):
        return (self.root / key).is_file()

    def read_bytes(self, key):
        return (self.root / key).read_bytes()

    def write_bytes(self, key, data, content_type=None):
        self._path(key).write_bytes(data)

    def list(self, prefix):
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())

    def move(self, src, dst):
        shutil.move(self.root / src, self._path(dst))


class S3Store(Store):
    def __init__(self, bucket):
        import boto3
        from botocore.exceptions import ClientError

        self.bucket = bucket
        self.s3 = boto3.client("s3")
        self._client_error = ClientError

    def exists(self, key):
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except self._client_error:
            return False

    def read_bytes(self, key):
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def write_bytes(self, key, data, content_type=None):
        extra = {"ContentType": content_type} if content_type else {}
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, **extra)

    def list(self, prefix):
        keys = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys.extend(obj["Key"] for obj in page.get("Contents", []))
        return sorted(keys)

    def move(self, src, dst):
        self.s3.copy_object(Bucket=self.bucket, Key=dst, CopySource={"Bucket": self.bucket, "Key": src})
        self.s3.delete_object(Bucket=self.bucket, Key=src)


def get_store():
    bucket = os.getenv("DATA_BUCKET")
    if bucket:
        return S3Store(bucket)
    return LocalStore(os.getenv("LOCAL_STORE", "out"))
