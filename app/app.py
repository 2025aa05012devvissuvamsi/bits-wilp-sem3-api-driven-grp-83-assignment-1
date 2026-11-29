import io
import json
import os
import re

import boto3
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Group 83 - House Price Pipeline", page_icon=":material/home_work:", layout="wide")
st.html("""
<style>
.block-container {padding-top: 1.2rem; padding-bottom: 1rem; padding-left: 2rem; padding-right: 2rem;}
[data-testid="stVerticalBlock"] {gap: 0.6rem;}
[data-testid="stMetric"] {padding: 0.4rem 0.7rem;}
[data-testid="stMetricValue"] {font-size: 1.5rem;}
[data-testid="stMetricLabel"] p {font-size: 0.85rem;}
h2 {font-size: 1.6rem !important; padding: 0.2rem 0 !important;}
h3 {font-size: 1.2rem !important; padding: 0.4rem 0 0.2rem !important;}
[data-testid="stSidebarContent"] [data-testid="stVerticalBlock"] {gap: 0.5rem;}
</style>
""")

# on streamlit cloud the keys come from the app secrets, locally from ~/.aws
try:
    aws_secrets = st.secrets.get("aws")
except Exception:
    aws_secrets = None
try:
    app_secrets = dict(st.secrets.get("app", {}))
except Exception:
    app_secrets = {}
if aws_secrets:
    os.environ.setdefault("AWS_ACCESS_KEY_ID", aws_secrets["access_key_id"])
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", aws_secrets["secret_access_key"])
    os.environ.setdefault("AWS_REGION", aws_secrets.get("region", "ap-southeast-2"))

import aws_api  # noqa: E402
from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError  # noqa: E402
from streamlit import config as st_config  # noqa: E402
from aws_api import PipelineApi  # noqa: E402
from api_catalog import REQUESTS, build, postman_collection, postman_environment, send  # noqa: E402
from sample_data import SAMPLE_TYPES, sample_rows, to_csv  # noqa: E402
from insights import key_findings  # noqa: E402
from team import GROUP, MEMBERS, bits_id, member_rows  # noqa: E402

STEPS = ["GenerateBatch", "Ingest", "Preprocess", "EDA"]
STATUS_COLOR = {"SUCCEEDED": "green", "FAILED": "red", "RUNNING": "orange", "ABORTED": "gray", "TIMED_OUT": "red"}
FILL = {"SUCCEEDED": "#d4edda", "FAILED": "#f8d7da", "RUNNING": "#fff3cd"}
CHART_GROUPS = [("uni_", "Univariate"), ("bi_", "Bivariate"), ("bin_", "Binning"), ("feature_", "Feature importance")]
S3_FOLDERS = ["(all)", "raw/", "curated/", "processed/", "incoming/", "rejected/", "reports/"]


# data access, cached so tab switches don't hammer the apis

@st.cache_resource
def _api(version):
    return PipelineApi()


def get_api():
    # rebuilt when aws_api.py changes, otherwise the cached client keeps the old class
    return _api(os.path.getmtime(aws_api.__file__))


@st.cache_data(ttl=20, show_spinner=False)
def fetch(name, *args):
    return getattr(get_api(), name)(*args)


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_report(run_id, name):
    return get_api().read_json(f"reports/{run_id}/{name}")


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_bytes(key):
    return get_api().read_bytes(key)


@st.cache_data(ttl=60, show_spinner=False)
def fetch_logs(limit, group, nonce):
    return get_api().recent_logs(limit, group)


def refresh_all():
    fetch.clear()
    st.session_state.log_nonce = st.session_state.get("log_nonce", 0) + 1


def fmt_time(ts):
    if ts is None or (not isinstance(ts, str) and pd.isna(ts)):
        return ""
    return pd.Timestamp(ts).tz_convert(None).strftime("%d %b %H:%M:%S")


def badge(status):
    return f":{STATUS_COLOR.get(status, 'gray')}[● {status.title().replace('_', ' ')}]"


def table(rows, height=None, **kwargs):
    df = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]) or col in ("started", "stopped", "time", "modified", "updated", "created", "finished"):
            df[col] = df[col].map(fmt_time)
    config = kwargs.pop("column_config", {}) or {}
    for col in df.columns:
        if col not in config and df[col].dtype == object and df[col].astype(str).str.len().max() > 40:
            config[col] = st.column_config.TextColumn(width="medium")
    if height:
        kwargs["height"] = min(height, 360)
    elif len(df) > 10:
        kwargs["height"] = 360
    st.dataframe(df, hide_index=True, width="stretch", column_config=config, **kwargs)


def logs_panel(key, group=None, title="Latest log lines", limit=20):
    """Top-N newest log lines with a refresh button that only reloads this panel."""
    @st.fragment
    def panel():
        nonce_key = f"nonce_{key}"
        head, btn = st.columns([6, 1], vertical_alignment="center")
        head.markdown(f"**{title}** · newest {limit}")
        source = group or "/aws/lambda/grp83-housing-* (all 4 steps)"
        st.caption(f"Source: Amazon CloudWatch Logs · log group `{source}`")
        if btn.button(":material/refresh:", key=f"refresh_{key}", help="Load the latest log lines"):
            st.session_state[nonce_key] = st.session_state.get(nonce_key, 0) + 1
        nonce = st.session_state.get(nonce_key, 0) + st.session_state.get("log_nonce", 0)
        rows = fetch_logs(limit, group, nonce)
        if not rows:
            st.caption("No log lines yet.")
            return
        df = pd.DataFrame(rows).drop(columns=["request_id"])
        table(df, column_config={
            "level": st.column_config.TextColumn(width="small"),
            "message": st.column_config.TextColumn(width="medium"),
            "details": st.column_config.TextColumn(width="large"),
        })
    panel()


def flow_chart(step_status, trigger="schedule / manual"):
    def node(name):
        status = step_status.get(name)
        fill = FILL.get(status, "#eef2f7")
        return f'"{name}" [style="rounded,filled", fillcolor="{fill}", label="{name}\\n{(status or "").lower()}"];'

    dot = [
        "digraph { rankdir=LR; bgcolor=transparent;",
        'node [shape=box, fontname="Helvetica", fontsize=11, color="#7a8aa0"]; edge [color="#7a8aa0", fontcolor="#8a96a8"];',
        f'"trigger" [label="{trigger}", shape=oval, style=filled, fillcolor="#e3ecfa"];',
        '"s3" [label="S3 reports\\n(charts, json)", shape=cylinder, style=filled, fillcolor="#e3ecfa"];',
        *[node(s) for s in STEPS],
        '"trigger" -> "GenerateBatch" -> "Ingest" -> "Preprocess" -> "EDA" -> "s3";',
        "}",
    ]
    st.graphviz_chart("\n".join(dot), width="stretch")


FRIENDLY_ERRORS = {
    "AccessDenied": "AWS refused the request (missing permission).",
    "AccessDeniedException": "AWS refused the request (missing permission).",
    "ExecutionAlreadyExists": "A run was started a moment ago. Wait a second and try again.",
    "ResourceConflictException": "AWS is still applying the previous change. Try again in a few seconds.",
    "ConflictException": "AWS is still applying the previous change. Try again in a few seconds.",
    "ThrottlingException": "AWS is busy right now. Try again in a few seconds.",
    "ExpiredToken": "The AWS credentials have expired.",
    "ExpiredTokenException": "The AWS credentials have expired.",
    "UnrecognizedClientException": "The AWS credentials are not valid.",
    "InvalidSignatureException": "The AWS credentials are not valid.",
    "SignatureDoesNotMatch": "The AWS credentials are not valid.",
    "NoSuchKey": "The file was not found in S3.",
}
NOTICE_ICONS = {"success": ":material/check_circle:", "error": ":material/error:",
                "warning": ":material/warning:", "info": ":material/info:"}


def friendly_error(exc):
    if isinstance(exc, ClientError):
        code = exc.response["Error"]["Code"]
        return f"{FRIENDLY_ERRORS.get(code, exc.response['Error'].get('Message') or code)} (AWS error: {code})"
    if isinstance(exc, NoCredentialsError):
        return "No AWS credentials found on this machine. Run `aws configure` and restart the app."
    if isinstance(exc, EndpointConnectionError):
        return "Could not connect to AWS. Check the internet connection."
    return str(exc)


def notify(kind, text):
    # kept in session state so it survives the rerun that follows most actions
    st.session_state.notice = (kind, text)


def show_notice():
    notice = st.session_state.pop("notice", None)
    if notice:
        kind, text = notice
        getattr(st, kind)(text, icon=NOTICE_ICONS[kind])
        st.toast(text, icon=NOTICE_ICONS[kind])


def action(fn, success, failure):
    """Run a user action and leave a clear success/failure message for the user."""
    try:
        result = fn()
    except Exception as exc:
        notify("error", f"{failure} {friendly_error(exc)}")
        return None, False
    notify("success", success(result) if callable(success) else success)
    refresh_all()
    return result, True


def start_run(after=None, prefix=""):
    arn, ok = action(api.start_run,
                     lambda arn: f"{prefix}Pipeline started (run `{arn.rsplit(':', 1)[-1]}`). "
                                 "Progress is shown at the top of the page, it takes about a minute.",
                     "Could not start the pipeline.")
    if ok:
        st.session_state.active_run = arn
        if after:
            after()
    st.rerun()


def do_reset(clear_reports=False, after=None):
    _, ok = action(lambda: api.reset_dataset(clear_reports=clear_reports),
                   lambda n: f"Dataset reset. Removed {n} files; the next run starts again from the original 1,460 Kaggle rows."
                   if n else "Dataset was already clean, nothing to remove.",
                   "Reset failed.")
    if ok:
        fetch_report.clear()
        if after:
            after()
    st.rerun()


def do_schedule(enable, after=None):
    _, ok = action(lambda: api.set_schedule(enable),
                   "Auto-run is ON. EventBridge Scheduler will start the pipeline every 2 minutes."
                   if enable else "Auto-run is OFF. The pipeline only runs when you start it.",
                   "Could not change auto-run.")
    if ok and after:
        after()
    st.rerun()


def do_synthetic(enable):
    action(lambda: api.set_synthetic(enable),
           "Simulated batches ON. Each run adds 25 simulated listings." if enable
           else "Simulated batches OFF. Only uploaded files add rows now.",
           "Could not change simulated batches.")
    st.rerun()


def do_upload(file, run_after=False, after=None):
    rows = len(pd.read_csv(io.BytesIO(file.getvalue())))
    _, ok = action(lambda: api.upload(file.name, file.getvalue()),
                   f"Uploaded **{file.name}** ({rows} rows). It's waiting in incoming/ and will be loaded on the next run.",
                   f"Upload of {file.name} failed.")
    if ok and after:
        after()
    if ok and run_after:
        start_run(prefix=f"Uploaded **{file.name}** ({rows} rows). ")
    st.rerun()


def sample_download(key, primary=False):
    if not fetch("raw_exists"):
        st.info("The Kaggle data isn't in S3 yet. It is downloaded automatically on the first pipeline run, run it once and come back.", icon=":material/cloud_download:")
        return
    raw = pd.read_csv(io.BytesIO(fetch_bytes("raw/train.csv")))
    a, b = st.columns([2, 1])
    kind = a.selectbox("Sample type", list(SAMPLE_TYPES), format_func=SAMPLE_TYPES.get, key=f"kind_{key}",
                       help="'Similar' keeps the same relationships as the Kaggle data. "
                            "'Market shift' makes price follow living area, so correlations visibly change.")
    rows = b.number_input("Rows", min_value=20, max_value=2000, value=500, step=50, key=f"rows_{key}")
    st.download_button(f"Download sample ({rows} random rows)", to_csv(sample_rows(raw, rows, kind)),
                       f"housing_{kind}_{rows}.csv", icon=":material/download:", width="stretch",
                       type="primary" if primary else "secondary", key=f"dl_{key}")


def reset_panel(key):
    st.markdown("Removes all added rows, processed data and incoming/rejected files. "
                "The original 1,460 Kaggle rows stay; the next run starts from them.")
    clear = st.checkbox("Also delete old reports", key=f"clear_reports_{key}")
    if st.button("Reset now", key=f"reset_{key}", type="primary", icon=":material/restart_alt:"):
        do_reset(clear)


try:
    api = get_api()
except Exception as exc:
    st.error(f"Could not reach AWS: {exc}")
    st.stop()


# sidebar

with st.sidebar:
    dark = st.context.theme.type == "dark"
    if st.toggle("Dark mode", value=dark, key="dark_mode") != dark:
        st_config.set_option("theme.base", "light" if dark else "dark")
        st.rerun()

    st.subheader("Controls")
    if st.button("Run pipeline now", icon=":material/play_arrow:", type="primary", width="stretch"):
        start_run()

    schedule = fetch("schedule")
    on = schedule["state"] == "ENABLED"
    if st.toggle(f"Auto-run ({schedule['expression']})", value=on) != on:
        do_schedule(not on)

    synthetic = fetch("synthetic_enabled")
    if st.toggle("Simulated batches (+25 rows/run)", value=synthetic,
                 help="When off, only uploaded files add rows") != synthetic:
        do_synthetic(not synthetic)

    with st.popover("Reset dataset", icon=":material/restart_alt:", width="stretch"):
        reset_panel("sidebar")

    if st.button("Refresh everything", icon=":material/refresh:", width="stretch"):
        refresh_all()
        notify("info", "Refreshed with the latest data from AWS.")
        st.rerun()

    st.divider()
    st.caption("Kaggle House Prices data · AWS Step Functions + Lambda + S3 · region " + api.region)


# header + live run

owner_id = bits_id(app_secrets.get("owner"))
owner_name = MEMBERS.get(owner_id)
group_no = str(app_secrets.get("group") or GROUP)

with st.container(border=True):
    left, right = st.columns([5, 6], vertical_alignment="center")
    with left:
        st.markdown("## :material/real_estate_agent: House Price Data Pipeline")
        st.markdown("Pricing insights from **1,460 Ames, Iowa home sales** (Kaggle), kept fresh as new listings arrive. "
                    "Ingest → clean → explore, automated on AWS.")
        if owner_name:
            st.markdown(f":material/person: **{owner_name}** &nbsp;·&nbsp; :material/badge: {owner_id} "
                        f"&nbsp;·&nbsp; :material/groups: Group {group_no}")
            st.caption(f"This copy of the project is deployed and presented by {owner_name}.")
        elif owner_id:
            st.markdown(f":material/badge: {owner_id} &nbsp;·&nbsp; :material/groups: Group {group_no}")
            st.caption("This BITS ID isn't in the group list below, check the `owner` value in the app secrets.")
        else:
            st.markdown(f":material/groups: Group {group_no}")
            st.caption("Add `owner = \"<your BITS ID>\"` under `[app]` in the app secrets to show who runs this copy.")
    with right:
        st.markdown(f"**:material/home_work: Group {group_no} members**")
        st.dataframe(pd.DataFrame(member_rows(owner_id)).drop(columns=["email"]), hide_index=True, width="stretch",
                     column_config={"": st.column_config.TextColumn(width="small")})
top = st.container()
with top:
    show_notice()

executions = fetch("executions")
run_id = fetch("latest_run_id")
last = executions[0] if executions else None


def active_run():
    # only poll while a run we started is in flight, otherwise the page sits idle
    arn = st.session_state.get("active_run")
    if arn:
        st.fragment(run_every="4s")(active_run_panel)(arn)


def active_run_panel(arn):
    run = api.execution(arn)
    steps = {s["step"]: s for s in api.execution_steps(arn)}
    with st.container(border=True):
        st.markdown(f"**Run in progress** `{run['name']}` {badge(run['status'])}")
        cols = st.columns(len(STEPS))
        for col, name in zip(cols, STEPS):
            s = steps.get(name)
            status = s["status"] if s else "PENDING"
            secs = f" · {s['seconds']}s" if s and s["seconds"] else ""
            col.markdown(f"**{name}**  \n{badge(status)}{secs}")
        if run["error"]:
            st.error(f"{run['error']}: {run['cause']}")
    if run["status"] != "RUNNING":
        st.session_state.active_run = None
        notify(*run_outcome(run, steps))
        refresh_all()
        st.rerun(scope="app")


def run_outcome(run, steps):
    took = f" in {(run['stopped'] - run['started']).total_seconds():.0f}s" if run["stopped"] else ""
    if run["status"] == "SUCCEEDED":
        ingest = run["output"].get("ingest", {})
        text = f"Pipeline run finished successfully{took}."
        if ingest:
            text += f" Dataset now has {ingest['total_rows']:,} rows ({ingest['new_rows']} new)."
        rejected = ingest.get("rejected") or []
        if rejected:
            names = ", ".join(f"{r['file']} ({r['reason']})" for r in rejected)
            return "warning", text + f" {len(rejected)} file(s) were rejected: {names}."
        return "success", text
    failed = next((name for name, s in steps.items() if s["status"] == "FAILED"), None)
    reason = run.get("cause") or run.get("error") or "unknown error"
    try:
        reason = json.loads(reason).get("errorMessage", reason)
    except (ValueError, AttributeError):
        pass
    where = f" at step {failed}" if failed else ""
    return "error", f"Pipeline run {run['status'].lower().replace('_', ' ')}{where}: {reason}"


with top:
    active_run()

tabs = st.tabs([
    ":material/dashboard: Dashboard",
    ":material/account_tree: Pipeline",
    ":material/cleaning_services: Pre-processing",
    ":material/query_stats: EDA",
    ":material/description: Reports",
    ":material/upload_file: Upload data",
    ":material/api: APIs",
    ":material/cloud: AWS resources",
    ":material/info: About",
    ":material/history: History",
])


# dashboard

with tabs[0]:
    st.info("**Business problem** · A real-estate firm wants to price homes consistently. Which property features "
            "actually drive sale price? We ingest the Kaggle House Prices data, clean and explore it automatically on AWS, "
            "and keep the analysis up to date as new listings arrive.", icon=":material/lightbulb:")
    eda = fetch_report(run_id, "eda.json") if run_id else None
    done = [e for e in executions if e["status"] != "RUNNING"]
    ok = sum(e["status"] == "SUCCEEDED" for e in done)
    durations = [e["seconds"] for e in done if e["seconds"]]

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Houses in dataset", f"{eda['rows']:,}" if eda else "-", border=True)
    k2.metric("Last run", last["status"].title() if last else "-", fmt_time(last["started"]) if last else None,
              delta_color="off", border=True)
    k3.metric("Success rate", f"{100 * ok / len(done):.0f}%" if done else "-", f"last {len(done)} runs", delta_color="off", border=True)
    k4.metric("Avg run time", f"{sum(durations) / len(durations):.0f}s" if durations else "-", border=True)
    k5.metric("Auto-run", schedule["state"].title(), schedule["expression"], delta_color="off", border=True)

    live_flow = schedule["state"] == "ENABLED" or bool(st.session_state.get("active_run"))

    @st.fragment(run_every="5s" if live_flow else None)
    def latest_flow():
        # read straight from step functions so the diagram follows a run while it is in progress
        runs = api.executions(1)
        if not runs:
            st.caption("No runs yet.")
            return
        run = runs[0]
        trigger = "manual run" if run["name"].startswith("manual-") else "scheduled run"
        st.markdown(f"**Latest run** · {badge(run['status'])} · started {fmt_time(run['started'])} UTC"
                    + (f" · {run['seconds']:.0f}s" if run["seconds"] else ""))
        steps = {s["step"]: s["status"] for s in api.execution_steps(run["arn"])}
        flow_chart(steps, trigger=f"{trigger}\\n{fmt_time(run['started'])[-8:]}")

    latest_flow()




# pipeline

with tabs[1]:
    a, b = st.columns([2, 3])
    with a:
        st.subheader("How it works")
        st.markdown(
            "1. **GenerateBatch** - simulates new listings arriving (25 rows)\n"
            "2. **Ingest** - validates files in `incoming/`, adds good rows, rejects bad files\n"
            "3. **Preprocess** - stats, missing values, median imputation, min-max scaling\n"
            "4. **EDA** - correlations, binning, encoding, feature importance, charts"
        )
        st.markdown(f"Auto-run: **{schedule['expression']}** · currently {badge(schedule['state'])}")
        st.caption("Runs can also be started any time with **Run pipeline now** in the sidebar.")
    with b:
        st.subheader("Recent runs")
        if executions:
            df = pd.DataFrame(executions)
            df["trigger"] = df["name"].map(lambda n: "manual" if n.startswith("manual-") else "scheduled / console")
            df["run"] = df["name"].map(lambda n: n if n.startswith("manual-") else n[:8])
            table(df[["started", "trigger", "status", "seconds", "run"]], height=260)
        else:
            st.info("No runs yet.")

    if executions:
        st.subheader("Run details")
        pick = st.selectbox("Run", [e["name"] for e in executions], label_visibility="collapsed")
        chosen = next(e for e in executions if e["name"] == pick)
        detail = fetch("execution", chosen["arn"])
        steps = fetch("execution_steps", chosen["arn"])

        st.markdown(f"{badge(detail['status'])} · started {fmt_time(detail['started'])}"
                    + (f" · {chosen['seconds']}s" if chosen["seconds"] else ""))
        if detail["error"]:
            st.error(f"{detail['error']}: {detail['cause']}")

        out = detail["output"]
        if out:
            m = st.columns(5)
            m[0].metric("New rows", out.get("ingest", {}).get("new_rows", "-"))
            m[1].metric("Rejected files", len(out.get("ingest", {}).get("rejected", [])))
            m[2].metric("Total rows", out.get("ingest", {}).get("total_rows", "-"))
            m[3].metric("Numeric cells imputed", out.get("preprocess", {}).get("numeric_cells_imputed", "-"))
            m[4].metric("Top feature", out.get("eda", {}).get("top_feature", "-"))
            for r in out.get("ingest", {}).get("rejected", []):
                st.warning(f"Rejected **{r['file']}**: {r['reason']}")

        if steps:
            st.markdown("**Time per step (s)**")
            st.bar_chart(pd.DataFrame(steps).set_index("step")["seconds"], horizontal=True, height=180)


# pre-processing

with tabs[2]:
    if not run_id:
        st.info("No completed run yet.")
    else:
        pre = fetch_report(run_id, "preprocess.json")
        before = pre["before"]
        st.caption(f"Latest run `{run_id}`")

        m = st.columns(4)
        m[0].metric("Rows", f"{before['rows']:,}", border=True)
        m[1].metric("Columns", before["columns"], f"{before['numeric_columns']} numeric · {before['categorical_columns']} categorical",
                    delta_color="off", border=True)
        m[2].metric("Missing cells before", f"{before['missing_cells']:,}", f"in {len(before['missing'])} columns",
                    delta_color="off", border=True)
        m[3].metric("Missing cells after", pre["missing_after"], border=True)

        sub = st.tabs(["Missing values", "Summary statistics", "Data types", "Normalisation"])
        with sub[0]:
            a, b = st.columns(2)
            miss = pd.DataFrame(before["missing"]).T.reset_index(names="column")
            a.bar_chart(miss.set_index("column")["pct"], horizontal=True, x_label="% missing", height=420)
            with b:
                st.markdown("**Numeric columns → filled with median**")
                table(pd.DataFrame(pre["imputation"]["numeric"]).T.reset_index(names="column"))
                st.markdown("**Categorical blanks → 'None'**")
                st.caption(f"{pre['imputation']['categorical_cells_filled']:,} cells. In this dataset a blank usually means "
                           "the feature doesn't exist (no pool, no garage).")
        with sub[1]:
            st.dataframe(pd.DataFrame(before["numeric_summary"]).T, width="stretch")
            with st.expander("Categorical columns"):
                st.dataframe(pd.DataFrame(before["categorical_summary"]).T, width="stretch")
        with sub[2]:
            a, b = st.columns([1, 2])
            a.dataframe(pd.Series(before["dtype_counts"], name="columns").rename_axis("dtype"), width="stretch")
            b.dataframe(pd.Series(before["dtypes"], name="dtype").rename_axis("column"), width="stretch", height=360)
        with sub[3]:
            st.caption(f"Min-max scaling to 0-1 on {len(pre['scaling']['columns'])} numeric features (SalePrice kept as is).")
            st.dataframe(pd.DataFrame(pre["scaled_preview"]).T, width="stretch")


# eda

with tabs[3]:
    if not run_id:
        st.info("No completed run yet.")
    else:
        eda = fetch_report(run_id, "eda.json")
        st.caption(f"Latest run `{run_id}` · {eda['rows']:,} rows")
        with st.expander("Key findings", icon=":material/lightbulb:"):
            findings = key_findings(fetch_report(run_id, "preprocess.json"), eda)
            st.markdown("\n".join(f"- {point}" for point in findings))

        sub = st.tabs(["Correlations", "Binning & encoding", "Feature importance", "Charts"])
        with sub[0]:
            a, b, c = st.columns(3)
            a.markdown("**Numeric vs price** (Pearson r)")
            a.dataframe(pd.Series(eda["pearson_with_price"], name="r").head(12), width="stretch")
            b.markdown("**Categorical vs price** (correlation ratio)")
            b.dataframe(pd.Series(eda["correlation_ratio_with_price"], name="eta").head(12), width="stretch")
            c.markdown("**Strongest numeric pairs**")
            c.dataframe(pd.Series(eda["strongest_numeric_pairs"], name="r"), width="stretch")

            earlier = [r for r in fetch("report_runs") if r != run_id]
            if earlier:
                st.markdown("**How correlations changed**")
                base = st.selectbox("Compare latest run with", earlier, key="compare_run",
                                    help="Pick the run from before your upload")
                old = fetch_report(base, "eda.json")
                x, y = st.columns(2)
                for col, key, label in [(x, "pearson_with_price", "Numeric vs price (r)"),
                                        (y, "correlation_ratio_with_price", "Categorical vs price (eta)")]:
                    now, before = pd.Series(eda[key]), pd.Series(old[key])
                    feats = list(dict.fromkeys(list(now.index[:10]) + list(before.index[:10])))
                    cmp = pd.DataFrame({"before": before.reindex(feats), "now": now.reindex(feats)})
                    cmp["change"] = cmp["now"] - cmp["before"]
                    cmp = cmp.sort_values("now", ascending=False, key=abs)
                    col.markdown(f"{label} · {old['rows']:,} → {eda['rows']:,} rows")
                    col.dataframe(cmp, width="stretch", column_config={
                        "before": st.column_config.NumberColumn(format="%.3f"),
                        "now": st.column_config.NumberColumn(format="%.3f"),
                        "change": st.column_config.NumberColumn(format="%+.3f"),
                    })
            st.image(fetch_bytes(f"reports/{run_id}/charts/bi_corr_heatmap.png"), width=700)
        with sub[1]:
            a, b = st.columns(2)
            with a:
                for band, counts in eda["bins"].items():
                    st.markdown(f"**{band}**")
                    st.bar_chart(pd.Series(counts), height=160)
            with b:
                st.markdown("**Median price by age band**")
                st.dataframe(pd.Series(eda["median_price_by_age_band"], name="median price"), width="stretch")
                enc = eda["encoding"]
                st.markdown("**Encoding**")
                st.markdown(f"- Ordinal (quality Po→Ex as 1-5): {len(enc['ordinal'])} columns\n"
                            f"- One-hot: {len(enc['one_hot'])} columns\n"
                            f"- Shape {enc['shape_before']} → {enc['shape_after']}")
        with sub[2]:
            a, b = st.columns([2, 1])
            a.image(fetch_bytes(f"reports/{run_id}/charts/feature_importance.png"), width="stretch")
            b.dataframe(pd.Series(eda["feature_importance"], name="importance"), width="stretch")
            b.caption("Random forest refit on the current data every run, used only to rank features.")
        with sub[3]:
            charts = sorted(fetch("list_keys", f"reports/{run_id}/charts/"))
            group = st.segmented_control("Type", [g[1] for g in CHART_GROUPS], default="Univariate")
            prefix = next((p for p, label in CHART_GROUPS if label == group), "uni_")
            cols = st.columns(2)
            for i, key in enumerate(k for k in charts if k.rsplit("/", 1)[-1].startswith(prefix)):
                cols[i % 2].image(fetch_bytes(key), width="stretch")


# reports

with tabs[4]:
    runs = fetch("report_runs")
    if not runs:
        st.info("No reports yet.")
    else:
        pick = st.selectbox("Report for run", runs, help="Each run writes its own folder under reports/")
        files = fetch("files", f"reports/{pick}/")
        pre = fetch_report(pick, "preprocess.json")
        eda = fetch_report(pick, "eda.json")

        m = st.columns(4)
        m[0].metric("Rows", f"{eda['rows']:,}", border=True)
        m[1].metric("Missing cells", f"{pre['before']['missing_cells']:,}", border=True)
        m[2].metric("Charts", len(eda["charts"]), border=True)
        m[3].metric("Top feature", next(iter(eda["feature_importance"])), border=True)

        st.markdown("**Charts in this report**")
        group = st.segmented_control("Chart type", [g[1] for g in CHART_GROUPS], default="Univariate", key="report_charts")
        prefix = next((p for p, label in CHART_GROUPS if label == group), "uni_")
        pngs = [f["key"] for f in files if f["key"].rsplit("/", 1)[-1].startswith(prefix)]
        cols = st.columns(2)
        for i, key in enumerate(sorted(pngs)):
            cols[i % 2].image(fetch_bytes(key), width="stretch")


# upload

with tabs[5]:
    if not fetch("raw_exists"):
        st.info("The Kaggle data isn't in S3 yet. It is downloaded automatically on the first pipeline run, run it once and come back.", icon=":material/cloud_download:")
    else:
        raw = pd.read_csv(io.BytesIO(fetch_bytes("raw/train.csv")))

        st.subheader("1. Get the template")
        st.caption(f"Same {raw.shape[1]} columns as the Kaggle file. Samples are randomly generated every time you download.")
        a, b = st.columns([2, 1])
        with a:
            sample_download("upload_tab", primary=True)
        b.download_button("Empty template (headers only)", to_csv(raw.head(0)), "housing_template_empty.csv",
                          icon=":material/download:", width="stretch")

        st.subheader("2. Upload your file")
        file = st.file_uploader("CSV with new listings", type="csv")
        if file is not None:
            df = pd.read_csv(file)
            missing = [c for c in raw.columns if c not in df.columns]
            if missing:
                st.warning(f"{len(missing)} expected columns are missing (e.g. {', '.join(missing[:4])}). "
                           "The pipeline will move this file to rejected/.")
            else:
                st.success(f"{len(df)} rows · all {raw.shape[1]} columns present · "
                           f"{int(df.isna().sum().sum())} blank cells will be imputed")
            st.dataframe(df.head(10), width="stretch")
            c1, c2, _ = st.columns([1, 1, 2])
            if c1.button("Upload", icon=":material/cloud_upload:", width="stretch"):
                do_upload(file)
            if c2.button("Upload and run now", icon=":material/play_arrow:", type="primary", width="stretch"):
                do_upload(file, run_after=True)

        st.subheader("3. File status")
        all_files = pd.DataFrame(fetch("files", "incoming/") + fetch("files", "rejected/"))
        if all_files.empty:
            st.caption("No files yet.")
        else:
            all_files["file"] = all_files["key"].str.rsplit("/", n=1).str[-1]
            all_files["status"] = all_files["key"].map(
                lambda k: "ingested" if k.startswith("incoming/processed/") else "rejected" if k.startswith("rejected/") else "waiting")
            all_files["source"] = all_files["file"].map(lambda f: "upload" if f.startswith("upload_") else "auto batch")
            counts = all_files["status"].value_counts()
            m = st.columns(3)
            for col, s in zip(m, ["waiting", "ingested", "rejected"]):
                col.metric(s.title(), int(counts.get(s, 0)), border=True)
            show = st.pills("Show", ["waiting", "ingested", "rejected"], selection_mode="multi",
                            default=["waiting", "ingested", "rejected"])
            view = all_files[all_files["status"].isin(show or [])].sort_values("modified", ascending=False)
            table(view[["file", "status", "source", "size_kb", "modified"]].head(50), height=300)


# apis

@st.cache_data(ttl=60, show_spinner=False)
def api_variables():
    a = get_api()
    eda_fn = next(f for f in a._physical_ids("AWS::Lambda::Function") if f.endswith("-eda"))
    streams = a.logs.describe_log_streams(logGroupName=f"/aws/lambda/{eda_fn}", orderBy="LastEventTime",
                                          descending=True, limit=1)["logStreams"]
    runs = a.executions(1)
    return {
        "region": a.region,
        "accountId": a.state_machine_arn.split(":")[4],
        "stackName": a.stack_name,
        "stateMachineArn": a.state_machine_arn,
        "executionArn": runs[0]["arn"] if runs else "",
        "scheduleName": a.schedule_name,
        "functionName": eda_fn,
        "bucket": a.bucket,
        "logStreamName": streams[0]["logStreamName"] if streams else "",
    }


def mask(text):
    # never print the access key id or signature in full
    text = re.sub(r"(AKIA|ASIA)[A-Z0-9]{12}", r"\1************", text)
    return re.sub(r"Signature=[0-9a-f]{64}", "Signature=****", text)


def pretty(body):
    try:
        return json.dumps(json.loads(body), indent=2), "json"
    except ValueError:
        return body, "xml"


with tabs[6]:
    st.caption("The project is built on AWS service APIs. Send the same requests the app uses, "
               "or import them into Postman.")
    sub = st.tabs(["Try it", "Use in Postman"])

    with sub[0]:
        variables = api_variables()
        names = [r["name"] for r in REQUESTS]
        choice = st.selectbox("Request", names)
        req = REQUESTS[names.index(choice)]
        st.caption(f"{req['detail']} · service `{req['service']}` · expected status **{req['expect']}**")
        if req.get("side_effect"):
            st.warning("This one starts a real pipeline run.")

        url, headers, body = build(req, variables)
        st.markdown("**Request**")
        st.code(f"{req['method']} {url}\n" + "\n".join(f"{k}: {v}" for k, v in headers.items())
                + (f"\n\n{json.dumps(json.loads(body), indent=2)}" if body else ""), language="http")

        if st.button("Send request", icon=":material/send:", type="primary"):
            creds = boto3.Session().get_credentials().get_frozen_credentials()
            status, resp_headers, resp_body, sent = send(req, variables, creds)
            ok = status == req["expect"] or (req.get("bad_key") and status in (400, 403))
            st.markdown(f"**Response** · HTTP **{status}** "
                        + (":green[● as expected]" if ok else f":red[● expected {req['expect']}]"))
            with st.expander("Signed request headers (what was actually sent)"):
                st.code(mask("\n".join(f"{k}: {v}" for k, v in sent.items())), language="http")
            request_id = resp_headers.get("x-amzn-RequestId") or resp_headers.get("x-amz-request-id")
            if request_id:
                st.caption(f"AWS request id `{request_id}`")
            text, lang = pretty(resp_body)
            st.code(text[:20000], language=lang)

    with sub[1]:
        variables = api_variables()
        st.markdown(
            "1. Install **Postman** (desktop app or postman.com in the browser).\n"
            "2. Download the **collection** and **environment** below and import both (*File → Import*).\n"
            "3. Open the environment `grp83-aws`, paste the IAM user's **accessKey** and **secretKey** "
            "(from the access key .csv), save, and select it (top-right dropdown).\n"
            "4. Open any request → **Send**. The *Authorization* tab is already set to **AWS Signature** with the right "
            "service name, Postman signs each request for you.\n"
            "5. The *Tests* tab checks the status code (200 for normal calls, 400/404 for the error cases).\n"
            "6. To run them all at once: right-click the collection → **Run collection** → screenshot the results.\n"
        )
        st.info("Keys only go into the Postman environment on your machine. The collection file has no secrets in it.")
        c1, c2, _ = st.columns([1, 1, 2])
        c1.download_button("Postman collection", json.dumps(postman_collection(variables), indent=2),
                           "grp83-aws-apis.postman_collection.json", icon=":material/download:", width="stretch",
                           type="primary")
        c2.download_button("Postman environment", json.dumps(postman_environment(variables["region"]), indent=2),
                           "grp83-aws.postman_environment.json", icon=":material/download:", width="stretch")

        st.markdown("**Requests in the collection**")
        table(pd.DataFrame([{
            "request": r["name"],
            "method": r["method"],
            "url": build(r, variables)[0],
            "signing service": r["service"],
            "expected": r["expect"],
        } for r in REQUESTS]))


# aws resources

with tabs[7]:
    st.caption("Everything below is read live from the AWS APIs, so no AWS console access is needed.")
    aws = st.tabs(["Overview", "Step Functions", "Lambda", "Scheduler", "S3", "CloudWatch"])

    with aws[0]:
        stack = fetch("stack")
        m = st.columns(3)
        m[0].metric("Stack", stack["name"], border=True)
        m[1].metric("Status", stack["status"].replace("_", " ").title(), border=True)
        m[2].metric("Last deployed", fmt_time(stack["updated"]), border=True)
        st.caption(f"Stack id `{stack['id']}`")
        a, b = st.columns(2)
        a.markdown("**Outputs**")
        a.dataframe(pd.Series(stack["outputs"], name="value"), width="stretch")
        b.markdown("**Parameters**")
        b.dataframe(pd.Series(stack["parameters"], name="value"), width="stretch")
        st.markdown("**Resources**")
        table(fetch("stack_resources"), height=420)

    with aws[1]:
        sm = fetch("state_machine")
        st.markdown(f"**{sm['name']}** · {sm['type']} · {badge(sm['status'])} · logging `{sm['logging']}`")
        st.code(sm["arn"], language=None)
        st.caption(f"Role `{sm['role']}` · created {fmt_time(sm['created'])}")
        table(sm["steps"])
        with st.expander("Definition (Amazon States Language)"):
            st.json(sm["definition"])
        st.markdown("**Execution trace**")
        if executions:
            pick = st.selectbox("Execution", [e["name"] for e in executions], key="trace_pick")
            arn = next(e["arn"] for e in executions if e["name"] == pick)
            st.code(arn, language=None)
            table(fetch("execution_trace", arn), height=360)

    with aws[2]:
        funcs = fetch("functions")
        table(pd.DataFrame(funcs).drop(columns=["arn"]))
        pick = st.selectbox("Function", [f["function"] for f in funcs])
        fn = next(f for f in funcs if f["function"] == pick)
        st.code(fn["arn"], language=None)
        logs_panel(f"fn_{pick}", group=fn["log_group"], title=f"Logs · {pick}")

    with aws[3]:
        m = st.columns(3)
        m[0].metric("Schedule", schedule["name"], border=True)
        m[1].metric("Expression", schedule["expression"], border=True)
        m[2].metric("State", schedule["state"].title(), border=True)
        table([{"field": k, "value": str(v)} for k, v in schedule.items()])

    with aws[4]:
        st.markdown(f"Bucket **`{api.bucket}`**")
        folder = st.selectbox("Folder", S3_FOLDERS)
        files = pd.DataFrame(fetch("files", "" if folder == "(all)" else folder))
        if files.empty:
            st.caption("Empty.")
        else:
            st.caption(f"{len(files)} objects · {files['size_kb'].sum() / 1024:.1f} MB")
            table(files.sort_values("modified", ascending=False), height=380)
            key = st.selectbox("Download a file", files["key"].tolist())
            row = files[files["key"] == key].iloc[0]
            if row["size_kb"] < 5000:
                st.download_button(f"Download {key.rsplit('/', 1)[-1]}", fetch_bytes(key), key.rsplit("/", 1)[-1],
                                   icon=":material/download:")

    with aws[5]:
        a, b = st.columns(2)
        with a:
            st.markdown("**Log groups**")
            table(fetch("log_groups"))
        with b:
            st.markdown("**Alarms**")
            table(fetch("alarms"))
            if api.dashboard_url:
                st.link_button("Open CloudWatch dashboard (needs AWS login)", api.dashboard_url, icon=":material/open_in_new:")
        logs_panel("cw", title="Latest log lines · all steps")


# about

ARCHITECTURE = """
digraph {
  rankdir=LR; bgcolor=transparent; compound=true;
  node [shape=box, style="rounded,filled", fillcolor="#eef2f7", color="#7a8aa0", fontname="Helvetica", fontsize=10];
  edge [color="#7a8aa0", fontcolor="#8a96a8", fontsize=9, fontname="Helvetica"];
  kaggle [label="Kaggle API\ntrain.csv", fillcolor="#fdf1dc"];
  user [label="Streamlit app\n(boto3)", fillcolor="#e3ecfa"];
  sched [label="EventBridge Scheduler\nrate(2 minutes)"];
  subgraph cluster_sfn { label="Step Functions state machine"; fontname="Helvetica"; fontcolor="#8a96a8"; fontsize=10; color="#b8c4d6";
    gen [label="Lambda\ngenerate-batch"]; ing [label="Lambda\ningest"]; pre [label="Lambda\npreprocess"]; eda [label="Lambda\neda"];
    gen -> ing -> pre -> eda; }
  s3 [label="S3 bucket\nraw / incoming / curated\nprocessed / reports", shape=cylinder, fillcolor="#e8f5e9"];
  cw [label="CloudWatch\nlogs · metrics · dashboard · alarm", fillcolor="#fde8e8"];
  ecr [label="ECR\ncontainer image"];
  kaggle -> s3 [label="load_kaggle.py"];
  sched -> gen [lhead=cluster_sfn, label="start"];
  user -> gen [lhead=cluster_sfn, label="StartExecution"];
  user -> s3 [label="upload csv / read reports"];
  eda -> s3 [ltail=cluster_sfn, label="read / write"];
  eda -> cw [ltail=cluster_sfn, label="json logs + metrics"];
  ecr -> pre [lhead=cluster_sfn, style=dashed, label="image"];
}
"""

with tabs[8]:
    st.subheader("Architecture")
    st.graphviz_chart(ARCHITECTURE, width="stretch")


# history

STEP_MARK = {"SUCCEEDED": "✓", "FAILED": "✗", "RUNNING": "…"}


@st.cache_data(ttl=3600, show_spinner=False)
def finished_run(arn):
    # a finished run never changes, so its details are cached for an hour
    a = get_api()
    return a.execution_steps(arn), a.execution(arn)


def run_details(run):
    if run["status"] == "RUNNING":
        return api.execution_steps(run["arn"]), api.execution(run["arn"])
    return finished_run(run["arn"])


def step_cells(steps):
    by_name = {s["step"]: s for s in steps}
    cells = {}
    for name in STEPS:
        s = by_name.get(name)
        if not s:
            cells[name] = ""
            continue
        took = "" if s["seconds"] is None else f" {s['seconds']:.1f}s" if s["seconds"] < 10 else f" {s['seconds']:.0f}s"
        cells[name] = f"{STEP_MARK.get(s['status'], '?')}{took}"
    return cells


def history_rows(limit):
    rows = []
    for run in api.executions(limit):
        steps, detail = run_details(run)
        out = detail["output"]
        ingest = out.get("ingest", {})
        note = ""
        if out.get("generate_batch", {}).get("kaggle_downloaded"):
            note = "Kaggle data downloaded"
        if ingest.get("rejected"):
            note = f"{len(ingest['rejected'])} file(s) rejected"
        if detail["error"]:
            cause = detail["cause"] or detail["error"]
            try:
                cause = json.loads(cause).get("errorMessage", cause)
            except (ValueError, AttributeError):
                pass
            note = str(cause)[:120]
        rows.append({
            "started": run["started"],
            "trigger": "manual" if run["name"].startswith("manual-") else "auto",
            "status": run["status"],
            "took": f"{run['seconds']:.0f}s" if run["seconds"] else "",
            **step_cells(steps),
            "rows after": f"{ingest['total_rows']:,}" if ingest.get("total_rows") is not None else "",
            "new rows": f"+{ingest['new_rows']}" if ingest.get("new_rows") is not None else "",
            "note": note,
        })
    return rows


with tabs[9]:
    c1, c2, c3 = st.columns([1, 1, 4], vertical_alignment="bottom")
    limit = c1.selectbox("Show last", [10, 20, 50], index=1, format_func=lambda n: f"{n} runs")
    c2.button("Refresh", icon=":material/refresh:", key="history_refresh", width="stretch")
    live = schedule["state"] == "ENABLED" or bool(st.session_state.get("active_run"))
    c3.caption("Updates every 10 s while auto-run is on or a run is in progress." if live
               else "Every run of the pipeline, manual or scheduled, newest first.")

    @st.fragment(run_every="10s" if live else None)
    def history_view():
        rows = history_rows(limit)
        if not rows:
            st.info("No runs yet.")
            return
        df = pd.DataFrame(rows)
        ok = int((df["status"] == "SUCCEEDED").sum())
        failed = int(df["status"].isin(["FAILED", "TIMED_OUT", "ABORTED"]).sum())
        st.markdown(f"**{len(df)}** runs · :green[**{ok}** succeeded] · :red[**{failed}** failed] · "
                    f"**{int((df['trigger'] == 'auto').sum())}** auto / **{int((df['trigger'] == 'manual').sum())}** manual")
        df["status"] = df["status"].map(lambda s: f"{STEP_MARK.get(s, '')} {s.title().replace('_', ' ')}")
        table(df, column_config={
            "started": st.column_config.TextColumn("started (UTC)", width="small"),
            "trigger": st.column_config.TextColumn("via", width="small"),
            "status": st.column_config.TextColumn(width="small"),
            "rows after": st.column_config.TextColumn("rows", width="small"),
            "new rows": st.column_config.TextColumn("new", width="small"),
            "took": st.column_config.TextColumn(width="small"),
            **{name: st.column_config.TextColumn(width="small") for name in STEPS},
            "note": st.column_config.TextColumn(width="medium"),
        })

    history_view()
