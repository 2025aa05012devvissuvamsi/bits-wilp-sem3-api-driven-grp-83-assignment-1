import os

TARGET = "SalePrice"
ID_COL = "Id"

# stored as numbers in the csv but they are really category codes
NUMERIC_CODES = ["MSSubClass"]

RAW_KEY = "raw/train.csv"
CURATED_KEY = "curated/housing.csv"
CLEAN_KEY = "processed/housing_clean.csv"
SCALED_KEY = "processed/housing_scaled.csv"

INCOMING_PREFIX = "incoming/"
INCOMING_DONE_PREFIX = "incoming/processed/"
REJECTED_PREFIX = "rejected/"
REPORTS_PREFIX = "reports/"
LATEST_KEY = "reports/latest.json"

SYNTHETIC_ENABLED = os.getenv("SYNTHETIC_ENABLED", "true").lower() == "true"
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "25"))
# stop adding synthetic rows once the dataset reaches this size
MAX_ROWS = int(os.getenv("MAX_ROWS", "3000"))

METRICS_NAMESPACE = os.getenv("METRICS_NAMESPACE", "")
