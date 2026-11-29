import json
import logging
import os

from . import config

_RECORD_FIELDS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
ON_LAMBDA = "AWS_LAMBDA_FUNCTION_NAME" in os.environ


class _ConsoleFormatter(logging.Formatter):
    # lambda already writes json logs (LogFormat: JSON), this is just for running on a laptop
    def format(self, record):
        extras = {k: v for k, v in vars(record).items() if k not in _RECORD_FIELDS}
        line = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<7} {record.name}: {record.getMessage()}"
        if extras:
            line += "  " + json.dumps(extras, default=str)
        return line


def get_logger(name):
    root = logging.getLogger()
    if not ON_LAMBDA and not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_ConsoleFormatter())
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    return logging.getLogger(name)


def put_metrics(step, values):
    if not config.METRICS_NAMESPACE:
        return
    import boto3

    data = [
        {
            "MetricName": name,
            "Value": float(value),
            "Unit": "Count",
            "Dimensions": [{"Name": "Step", "Value": step}],
        }
        for name, value in values.items()
    ]
    boto3.client("cloudwatch").put_metric_data(Namespace=config.METRICS_NAMESPACE, MetricData=data)
