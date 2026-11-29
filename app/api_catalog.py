"""The AWS APIs behind the pipeline and the app, as plain HTTP requests.

Same definitions drive the "Try it" panel (signed with SigV4 and sent from the app)
and the Postman collection export, so what you test in Postman is exactly what the
app shows.
"""
import json
import re
import urllib.error
import urllib.request

from botocore.auth import S3SigV4Auth, SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

# what happens inside one pipeline run, in order
RUN_SEQUENCE = [
    ("EventBridge Scheduler (or the Run button)", "states:StartExecution", "Starts the workflow, every 2 minutes or on demand"),
    ("Step Functions", "lambda:Invoke → generate-batch", "Runs step 1"),
    ("generate-batch Lambda", "s3:GetObject raw/train.csv, curated/housing.csv", "Reads the Kaggle rows to sample from and the current size"),
    ("generate-batch Lambda", "s3:PutObject incoming/batch_<run>.csv", "Writes 25 simulated listings"),
    ("Step Functions", "lambda:Invoke → ingest", "Runs step 2"),
    ("ingest Lambda", "s3:ListObjectsV2 incoming/", "Finds files waiting to be loaded"),
    ("ingest Lambda", "s3:GetObject + s3:PutObject curated/housing.csv", "Validates files and appends good rows"),
    ("ingest Lambda", "s3:CopyObject + s3:DeleteObject", "Moves files to incoming/processed/ or rejected/"),
    ("Step Functions", "lambda:Invoke → preprocess", "Runs step 3"),
    ("preprocess Lambda", "s3:GetObject curated/ → s3:PutObject processed/, reports/<run>/preprocess.json",
     "Stats, missing values, imputation, scaling"),
    ("Step Functions", "lambda:Invoke → eda", "Runs step 4"),
    ("eda Lambda", "s3:GetObject processed/ → s3:PutObject reports/<run>/charts/*.png, eda.json, latest.json",
     "Correlations, binning, encoding, feature importance, charts"),
    ("Every Lambda", "cloudwatch:PutMetricData", "Rows, new rows, rejected files, missing cells, charts"),
    ("Lambda service", "logs:PutLogEvents", "Every log line, as JSON, into /aws/lambda/grp83-housing-*"),
    ("CloudWatch", "Alarm on states ExecutionsFailed", "Turns red if a run fails"),
]

def _sfn(target, body):
    return {"method": "POST", "service": "states", "url": "https://states.{{region}}.amazonaws.com/",
            "headers": {"Content-Type": "application/x-amz-json-1.0", "X-Amz-Target": f"AWSStepFunctions.{target}"},
            "body": body}


def _logs(target, body):
    return {"method": "POST", "service": "logs", "url": "https://logs.{{region}}.amazonaws.com/",
            "headers": {"Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": f"Logs_20140328.{target}"},
            "body": body}


def _get(service, url):
    return {"method": "GET", "service": service, "url": url, "headers": {}, "body": None}


REQUESTS = [
    dict(name="Step Functions · DescribeStateMachine", detail="Workflow definition (the flow)", expect=200,
         **_sfn("DescribeStateMachine", {"stateMachineArn": "{{stateMachineArn}}"})),
    dict(name="Step Functions · ListExecutions", detail="Recent runs", expect=200,
         **_sfn("ListExecutions", {"stateMachineArn": "{{stateMachineArn}}", "maxResults": 5})),
    dict(name="Step Functions · DescribeExecution", detail="One run: status, input, output", expect=200,
         **_sfn("DescribeExecution", {"executionArn": "{{executionArn}}"})),
    dict(name="Step Functions · GetExecutionHistory", detail="Step-by-step trace of a run", expect=200,
         **_sfn("GetExecutionHistory", {"executionArn": "{{executionArn}}", "maxResults": 20})),
    dict(name="Step Functions · StartExecution", detail="Starts a real pipeline run", expect=200, side_effect=True,
         **_sfn("StartExecution", {"stateMachineArn": "{{stateMachineArn}}", "input": "{\"trigger\": \"api-client\"}"})),
    dict(name="CloudFormation · DescribeStacks", detail="Deployment status and outputs (XML)", expect=200,
         **_get("cloudformation", "https://cloudformation.{{region}}.amazonaws.com/?Action=DescribeStacks"
                                  "&StackName={{stackName}}&Version=2010-05-15")),
    dict(name="CloudFormation · ListStackResources", detail="Every deployed resource (XML)", expect=200,
         **_get("cloudformation", "https://cloudformation.{{region}}.amazonaws.com/?Action=ListStackResources"
                                  "&StackName={{stackName}}&Version=2010-05-15")),
    dict(name="EventBridge Scheduler · GetSchedule", detail="The every-2-minutes schedule", expect=200,
         **_get("scheduler", "https://scheduler.{{region}}.amazonaws.com/schedules/{{scheduleName}}")),
    dict(name="Lambda · GetFunction", detail="How the EDA step is deployed", expect=200,
         **_get("lambda", "https://lambda.{{region}}.amazonaws.com/2015-03-31/functions/{{functionName}}")),
    dict(name="S3 · ListObjectsV2", detail="Report files in the bucket (XML)", expect=200,
         **_get("s3", "https://{{bucket}}.s3.{{region}}.amazonaws.com/?list-type=2&prefix=reports%2F&max-keys=10")),
    dict(name="CloudWatch Logs · DescribeLogGroups", detail="Log groups of the 4 steps", expect=200,
         **_logs("DescribeLogGroups", {"logGroupNamePrefix": "/aws/lambda/grp83-housing"})),
    dict(name="CloudWatch Logs · GetLogEvents", detail="Latest log lines from the EDA step", expect=200,
         **_logs("GetLogEvents", {"logGroupName": "/aws/lambda/{{functionName}}", "logStreamName": "{{logStreamName}}",
                                  "limit": 10, "startFromHead": False})),
    dict(name="CloudWatch · DescribeAlarms", detail="Failed-run alarm state (XML)", expect=200,
         **_get("monitoring", "https://monitoring.{{region}}.amazonaws.com/?Action=DescribeAlarms"
                              "&AlarmNamePrefix=grp83&Version=2010-08-01")),
    # error cases, to show the status codes
    dict(name="Error · state machine that doesn't exist", detail="Expect 400 StateMachineDoesNotExist", expect=400,
         **_sfn("DescribeStateMachine", {"stateMachineArn": "arn:aws:states:{{region}}:{{accountId}}:stateMachine:does-not-exist"})),
    dict(name="Error · function that doesn't exist", detail="Expect 404 ResourceNotFoundException", expect=404,
         **_get("lambda", "https://lambda.{{region}}.amazonaws.com/2015-03-31/functions/grp83-housing-missing")),
    dict(name="Error · schedule that doesn't exist", detail="Expect 404 ResourceNotFoundException", expect=404,
         **_get("scheduler", "https://scheduler.{{region}}.amazonaws.com/schedules/no-such-schedule")),
    dict(name="Error · wrong secret key", detail="Expect 400/403, the signature doesn't match", expect=400, bad_key=True,
         **_sfn("ListExecutions", {"stateMachineArn": "{{stateMachineArn}}", "maxResults": 1})),
]


def fill(text, variables):
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(variables.get(m.group(1), m.group(0))), text)


def build(req, variables):
    url = fill(req["url"], variables)
    body = fill(json.dumps(req["body"]), variables) if req["body"] is not None else None
    return url, dict(req["headers"]), body


def send(req, variables, credentials):
    """Sign with SigV4 and send, like Postman does. Returns (status, headers, body, sent_headers)."""
    url, headers, body = build(req, variables)
    if req.get("bad_key"):
        credentials = Credentials(credentials.access_key, "wrong-secret-key", credentials.token)
    aws_req = AWSRequest(method=req["method"], url=url, data=body, headers=headers)
    signer = S3SigV4Auth if req["service"] == "s3" else SigV4Auth
    signer(credentials, req["service"], variables["region"]).add_auth(aws_req)
    prepared = aws_req.prepare()

    data = prepared.body.encode("utf-8") if isinstance(prepared.body, str) else prepared.body
    http = urllib.request.Request(prepared.url, data=data, headers=dict(prepared.headers), method=req["method"])
    try:
        with urllib.request.urlopen(http, timeout=20) as resp:
            status, resp_headers, raw = resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        status, resp_headers, raw = err.code, dict(err.headers), err.read()
    return status, resp_headers, raw.decode("utf-8", "replace"), dict(prepared.headers)


def postman_collection(variables):
    """Postman v2.1 collection; keys come from a Postman environment, never from this file."""
    items = []
    for req in REQUESTS:
        secret = "wrong-secret-key" if req.get("bad_key") else "{{secretKey}}"
        item = {
            "name": req["name"],
            "request": {
                "method": req["method"],
                "description": req["detail"],
                "header": [{"key": k, "value": v} for k, v in req["headers"].items()],
                "url": req["url"],
                "auth": {"type": "awsv4", "awsv4": [
                    {"key": "accessKey", "value": "{{accessKey}}", "type": "string"},
                    {"key": "secretKey", "value": secret, "type": "string"},
                    {"key": "region", "value": "{{region}}", "type": "string"},
                    {"key": "service", "value": req["service"], "type": "string"},
                ]},
            },
            "event": [{"listen": "test", "script": {"type": "text/javascript", "exec": [
                f"pm.test('status is {req['expect']}', function () {{",
                f"    pm.expect(pm.response.code).to.be.oneOf([{req['expect']}{', 403' if req.get('bad_key') else ''}]);",
                "});",
            ]}}],
        }
        if req["body"] is not None:
            item["request"]["body"] = {"mode": "raw", "raw": json.dumps(req["body"], indent=2)}
        items.append(item)

    public = ["region", "accountId", "stackName", "stateMachineArn", "executionArn", "scheduleName", "functionName", "bucket", "logStreamName"]
    return {
        "info": {
            "name": "Group 83 - House price pipeline AWS APIs",
            "description": "AWS service APIs used by the pipeline and the app. Set accessKey and secretKey in a Postman environment.",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": items,
        "variable": [{"key": k, "value": variables.get(k, "")} for k in public],
    }


def postman_environment(region):
    return {
        "name": "grp83-aws",
        "values": [
            {"key": "accessKey", "value": "", "type": "secret", "enabled": True},
            {"key": "secretKey", "value": "", "type": "secret", "enabled": True},
            {"key": "region", "value": region, "type": "default", "enabled": True},
        ],
    }
