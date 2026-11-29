"""Thin wrapper over the AWS service APIs the app uses.

Everything is looked up from the CloudFormation stack outputs, so the only thing
the app needs to know is the stack name and region.
"""
import json
import os
from datetime import datetime, timezone

import boto3

REGION = os.getenv("AWS_REGION", "ap-southeast-2")
STACK_NAME = os.getenv("STACK_NAME", "grp83-housing-pipeline")


def _jsonable(resp):
    resp = dict(resp)
    resp.pop("ResponseMetadata", None)
    return json.loads(json.dumps(resp, default=str))


class PipelineApi:
    def __init__(self, region=REGION, stack_name=STACK_NAME):
        session = boto3.Session(region_name=region)
        self.region = region
        self.stack_name = stack_name
        self.cfn = session.client("cloudformation")
        self.sfn = session.client("stepfunctions")
        self.scheduler = session.client("scheduler")
        self.lam = session.client("lambda")
        self.s3 = session.client("s3")
        self.logs = session.client("logs")
        self.cw = session.client("cloudwatch")

        outputs = self.stack()["outputs"]
        self.bucket = outputs["DataBucketName"]
        self.state_machine_arn = outputs["StateMachineArn"]
        self.schedule_name = outputs["ScheduleName"]
        self.dashboard_url = outputs.get("DashboardUrl")

    # cloudformation (deployment)

    def stack(self):
        s = self.cfn.describe_stacks(StackName=self.stack_name)["Stacks"][0]
        return {
            "name": s["StackName"],
            "id": s["StackId"],
            "status": s["StackStatus"],
            "description": s.get("Description", ""),
            "created": s["CreationTime"],
            "updated": s.get("LastUpdatedTime", s["CreationTime"]),
            "outputs": {o["OutputKey"]: o["OutputValue"] for o in s.get("Outputs", [])},
            "parameters": {p["ParameterKey"]: p.get("ParameterValue") for p in s.get("Parameters", [])},
        }

    def stack_resources(self):
        rows = []
        for page in self.cfn.get_paginator("list_stack_resources").paginate(StackName=self.stack_name):
            for r in page["StackResourceSummaries"]:
                rows.append({
                    "type": r["ResourceType"],
                    "logical_id": r["LogicalResourceId"],
                    "physical_id": r.get("PhysicalResourceId", ""),
                    "status": r["ResourceStatus"],
                    "updated": r["LastUpdatedTimestamp"],
                })
        return rows

    def _physical_ids(self, resource_type):
        return sorted(r["physical_id"] for r in self.stack_resources() if r["type"] == resource_type)

    # step functions (flow)

    def state_machine(self):
        sm = self.sfn.describe_state_machine(stateMachineArn=self.state_machine_arn)
        definition = json.loads(sm["definition"])
        steps, name = [], definition["StartAt"]
        while name:
            state = definition["States"][name]
            steps.append({
                "step": name,
                "type": state["Type"],
                "function": state.get("Parameters", {}).get("FunctionName", "").split(":")[-1],
            })
            name = None if state.get("End") else state.get("Next")
        return {
            "name": sm["name"],
            "arn": sm["stateMachineArn"],
            "status": sm["status"],
            "type": sm["type"],
            "role": sm["roleArn"],
            "created": sm["creationDate"],
            "logging": sm.get("loggingConfiguration", {}).get("level"),
            "steps": steps,
            "definition": definition,
        }

    def executions(self, limit=20):
        rows = []
        for e in self.sfn.list_executions(stateMachineArn=self.state_machine_arn, maxResults=limit)["executions"]:
            stop = e.get("stopDate")
            rows.append({
                "name": e["name"],
                "status": e["status"],
                "started": e["startDate"],
                "stopped": stop,
                "seconds": round((stop - e["startDate"]).total_seconds(), 1) if stop else None,
                "arn": e["executionArn"],
            })
        return rows

    def execution(self, arn):
        e = self.sfn.describe_execution(executionArn=arn)
        return {
            "name": e["name"], "status": e["status"], "started": e["startDate"], "stopped": e.get("stopDate"),
            "error": e.get("error"), "cause": e.get("cause"),
            "input": json.loads(e.get("input") or "{}"),
            "output": json.loads(e.get("output") or "{}"),
        }

    def _history(self, arn):
        return self.sfn.get_execution_history(executionArn=arn, maxResults=500)["events"]

    def execution_steps(self, arn):
        events = self._history(arn)
        steps = {}
        failed = any(ev["type"] in ("ExecutionFailed", "ExecutionAborted", "ExecutionTimedOut") for ev in events)
        for ev in events:
            if ev["type"].endswith("StateEntered"):
                name = ev["stateEnteredEventDetails"]["name"]
                steps[name] = {"step": name, "status": "RUNNING", "started": ev["timestamp"], "finished": None, "seconds": None}
            elif ev["type"].endswith("StateExited"):
                name = ev["stateExitedEventDetails"]["name"]
                s = steps[name]
                s.update(status="SUCCEEDED", finished=ev["timestamp"],
                         seconds=round((ev["timestamp"] - s["started"]).total_seconds(), 1))
        if failed:
            for s in steps.values():
                if s["status"] == "RUNNING":
                    s["status"] = "FAILED"
        return list(steps.values())

    def execution_trace(self, arn):
        events = self._history(arn)
        start = events[0]["timestamp"] if events else None
        rows, current = [], ""
        for ev in events:
            details = ev.get("stateEnteredEventDetails") or ev.get("stateExitedEventDetails")
            if details:
                current = details["name"]
            rows.append({
                "id": ev["id"],
                "event": ev["type"],
                "step": current,
                "time": ev["timestamp"],
                "elapsed_ms": int((ev["timestamp"] - start).total_seconds() * 1000),
            })
        return rows

    def start_run(self):
        name = "manual-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        resp = self.sfn.start_execution(stateMachineArn=self.state_machine_arn, name=name,
                                        input=json.dumps({"trigger": "manual"}))
        return resp["executionArn"]

    # eventbridge scheduler

    def schedule(self):
        s = self.scheduler.get_schedule(Name=self.schedule_name)
        return {
            "name": s["Name"],
            "arn": s["Arn"],
            "group": s.get("GroupName"),
            "state": s["State"],
            "expression": s["ScheduleExpression"],
            "target": s["Target"]["Arn"],
            "role": s["Target"]["RoleArn"],
            "input": s["Target"].get("Input"),
            "created": s.get("CreationDate"),
            "modified": s.get("LastModificationDate"),
        }

    def set_schedule(self, enabled):
        s = self.scheduler.get_schedule(Name=self.schedule_name)
        params = {k: s[k] for k in ("Name", "GroupName", "ScheduleExpression", "FlexibleTimeWindow", "Target") if k in s}
        for k in ("Description", "ScheduleExpressionTimezone", "StartDate", "EndDate", "KmsKeyArn", "ActionAfterCompletion"):
            if s.get(k):
                params[k] = s[k]
        params["State"] = "ENABLED" if enabled else "DISABLED"
        self.scheduler.update_schedule(**params)

    # lambda

    def functions(self):
        rows = []
        for name in self._physical_ids("AWS::Lambda::Function"):
            cfg = self.lam.get_function(FunctionName=name)["Configuration"]
            rows.append({
                "function": cfg["FunctionName"],
                "arn": cfg["FunctionArn"],
                "package": cfg.get("PackageType"),
                "memory_mb": cfg["MemorySize"],
                "timeout_s": cfg["Timeout"],
                "arch": ",".join(cfg.get("Architectures", [])),
                "state": cfg.get("State"),
                "last_modified": cfg["LastModified"][:19].replace("T", " "),
                "handler": " ".join(cfg.get("ImageConfigResponse", {}).get("ImageConfig", {}).get("Command", [])),
                "log_group": cfg.get("LoggingConfig", {}).get("LogGroup"),
            })
        return rows

    # s3

    def read_json(self, key):
        return json.loads(self.read_bytes(key))

    def read_bytes(self, key):
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def list_keys(self, prefix):
        return [f["key"] for f in self.files(prefix)]

    def files(self, prefix=""):
        rows = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            for o in page.get("Contents", []):
                rows.append({"key": o["Key"], "size_kb": round(o["Size"] / 1024, 1), "modified": o["LastModified"]})
        return rows

    def report_runs(self):
        # only finished runs: eda.json is the last file a run writes
        keys = self.list_keys("reports/")
        runs = {k.split("/")[1] for k in keys if k.endswith("/eda.json")}
        return sorted(runs, reverse=True)

    def latest_run_id(self):
        try:
            return self.read_json("reports/latest.json")["run_id"]
        except self.s3.exceptions.NoSuchKey:
            return None

    def key_exists(self, key):
        return bool(self.s3.list_objects_v2(Bucket=self.bucket, Prefix=key, MaxKeys=1).get("KeyCount"))

    def curated_exists(self):
        return self.key_exists("curated/housing.csv")

    def raw_exists(self):
        return self.key_exists("raw/train.csv")

    def reset_dataset(self, clear_reports=False):
        """Back to the original Kaggle rows: drops curated/processed data and all incoming/rejected files.

        raw/train.csv is kept, the next run rebuilds curated/ from it.
        """
        prefixes = ["curated/", "processed/", "incoming/", "rejected/"] + (["reports/"] if clear_reports else [])
        keys = [k for p in prefixes for k in self.list_keys(p)]
        for i in range(0, len(keys), 1000):
            chunk = [{"Key": k} for k in keys[i:i + 1000]]
            self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": chunk, "Quiet": True})
        return len(keys)

    def _batch_function(self):
        return next(f for f in self._physical_ids("AWS::Lambda::Function") if f.endswith("generate-batch"))

    def synthetic_enabled(self):
        env = self.lam.get_function_configuration(FunctionName=self._batch_function())["Environment"]["Variables"]
        return env.get("SYNTHETIC_ENABLED", "true") == "true"

    def set_synthetic(self, enabled):
        name = self._batch_function()
        env = self.lam.get_function_configuration(FunctionName=name)["Environment"]["Variables"]
        env["SYNTHETIC_ENABLED"] = "true" if enabled else "false"
        self.lam.update_function_configuration(FunctionName=name, Environment={"Variables": env})
        # a second update while this one is in progress fails, so wait for it to land
        self.lam.get_waiter("function_updated_v2").wait(FunctionName=name)

    def upload(self, filename, data):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        key = f"incoming/upload_{stamp}_{filename}"
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="text/csv")
        return key

    # cloudwatch

    def log_groups(self):
        names = set(self._physical_ids("AWS::Logs::LogGroup"))
        rows = []
        for page in self.logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix="/aws/"):
            for g in page["logGroups"]:
                if g["logGroupName"] in names:
                    rows.append({
                        "log_group": g["logGroupName"],
                        "retention_days": g.get("retentionInDays"),
                        "stored_kb": round(g.get("storedBytes", 0) / 1024, 1),
                        "created": datetime.fromtimestamp(g["creationTime"] / 1000, timezone.utc),
                    })
        return sorted(rows, key=lambda r: r["log_group"])

    def _lambda_log_groups(self):
        return [g for g in self._physical_ids("AWS::Logs::LogGroup") if g.startswith("/aws/lambda/")]

    def recent_logs(self, limit=20, group=None):
        """Latest app log lines (newest first) from one or all of the step log groups."""
        groups = [group] if group else self._lambda_log_groups()
        rows = []
        for g in groups:
            streams = self.logs.describe_log_streams(logGroupName=g, orderBy="LastEventTime", descending=True, limit=3)
            for stream in streams["logStreams"]:
                events = self.logs.get_log_events(logGroupName=g, logStreamName=stream["logStreamName"],
                                                  startFromHead=False, limit=limit * 3)["events"]
                for ev in events:
                    row = self._parse_log(ev, g)
                    if row:
                        rows.append(row)
        rows.sort(key=lambda r: r["time"], reverse=True)
        return rows[:limit]

    @staticmethod
    def _parse_log(ev, group):
        try:
            msg = json.loads(ev["message"])
        except ValueError:
            return None
        if "level" not in msg:  # lambda platform start/report lines
            return None
        extra = {k: v for k, v in msg.items() if k not in ("timestamp", "level", "message", "logger", "requestId")}
        step = group.split("grp83-housing-", 1)[-1]
        return {
            "time": datetime.fromtimestamp(ev["timestamp"] / 1000, timezone.utc),
            "step": step,
            "level": msg["level"],
            "message": msg["message"],
            "run_id": extra.pop("run_id", ""),
            "details": json.dumps(extra, default=str) if extra else "",
            "request_id": msg.get("requestId", ""),
        }

    def alarms(self):
        names = self._physical_ids("AWS::CloudWatch::Alarm")
        if not names:
            return []
        resp = self.cw.describe_alarms(AlarmNames=names)
        return [{
            "alarm": a["AlarmName"],
            "state": a["StateValue"],
            "metric": f"{a['Namespace']} / {a['MetricName']}",
            "threshold": f"{a['ComparisonOperator']} {a['Threshold']}",
            "updated": a["StateUpdatedTimestamp"],
        } for a in resp["MetricAlarms"]]

    # raw responses for the API view

    RAW_CALLS = [
        "cloudformation:DescribeStacks",
        "cloudformation:ListStackResources",
        "states:DescribeStateMachine",
        "states:ListExecutions",
        "states:GetExecutionHistory",
        "scheduler:GetSchedule",
        "lambda:GetFunction",
        "s3:ListObjectsV2",
        "logs:DescribeLogGroups",
        "cloudwatch:DescribeAlarms",
    ]

    def raw(self, call):
        latest = lambda: self.sfn.list_executions(stateMachineArn=self.state_machine_arn, maxResults=1)["executions"][0]["executionArn"]  # noqa: E731
        calls = {
            "cloudformation:DescribeStacks": lambda: self.cfn.describe_stacks(StackName=self.stack_name),
            "cloudformation:ListStackResources": lambda: self.cfn.list_stack_resources(StackName=self.stack_name),
            "states:DescribeStateMachine": lambda: self.sfn.describe_state_machine(stateMachineArn=self.state_machine_arn),
            "states:ListExecutions": lambda: self.sfn.list_executions(stateMachineArn=self.state_machine_arn, maxResults=5),
            "states:GetExecutionHistory": lambda: self.sfn.get_execution_history(executionArn=latest(), maxResults=10),
            "scheduler:GetSchedule": lambda: self.scheduler.get_schedule(Name=self.schedule_name),
            "lambda:GetFunction": lambda: self.lam.get_function(FunctionName=self._physical_ids("AWS::Lambda::Function")[0]),
            "s3:ListObjectsV2": lambda: self.s3.list_objects_v2(Bucket=self.bucket, Prefix="reports/", MaxKeys=10),
            "logs:DescribeLogGroups": lambda: self.logs.describe_log_groups(logGroupNamePrefix="/aws/lambda/grp83"),
            "cloudwatch:DescribeAlarms": lambda: self.cw.describe_alarms(AlarmNamePrefix="grp83"),
        }
        resp = calls[call]()
        return resp.get("ResponseMetadata", {}).get("HTTPStatusCode"), _jsonable(resp)
