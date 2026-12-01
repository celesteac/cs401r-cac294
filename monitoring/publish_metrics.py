"""
NorthStar - publish model-layer and business-layer metrics to CloudWatch.

Lab 6 Task 1. Runs on the operator's laptop AFTER an Evidently processing job
has completed. It never runs inside the job: installing Evidently there leaves
botocore on an unsupported urllib3, and the ModelMonitorExecution role has no
CloudWatch write on purpose.

    python monitoring/publish_metrics.py \
        --bucket northstar-dev-data-<account> --job nsc-evidently-<epoch>

Publishes to namespace NorthStar/ChurnModel, dimension EndpointName:

  Model layer
    DriftDetected             1 if the run's drift_violations.json reports drift, else 0
    DriftViolationCount       number of features in violation
  Business layer
    ChurnAlertVolume          captured champion predictions with score >= the
                              alert cutoff (the customers the retention
                              campaign would contact) in the lookback window
    ChurnAlertVolumeVs7dAvg   ChurnAlertVolume / mean of its last 7 daily maxima
                              (1.0 when there is no history yet)

Four metric names x one dimension = four billed custom metrics.
"""

import argparse
import datetime as dt
import json
import statistics

import boto3

NAMESPACE = "NorthStar/ChurnModel"


def latest_job(s3, bucket: str) -> str:
    """Most recent job folder under monitoring/reports/."""
    resp = s3.list_objects_v2(Bucket=bucket, Prefix="monitoring/reports/", Delimiter="/")
    jobs = sorted(p["Prefix"].split("/")[-2] for p in resp.get("CommonPrefixes", []))
    if not jobs:
        raise SystemExit(f"no drift reports under s3://{bucket}/monitoring/reports/")
    return jobs[-1]


def read_violations(s3, bucket: str, job: str) -> dict:
    key = f"monitoring/reports/{job}/drift_violations.json"
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def count_alerts(s3, bucket: str, endpoint: str, variant: str,
                 cutoff: float, hours: int) -> tuple[int, int]:
    """Count captured predictions at or above the cutoff in the last `hours`.

    Duplicate payloads (smoke-test / split-check traffic) are counted once, the
    same way evidently_drift.load_capture drops them.
    """
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    prefix = f"datacapture/{endpoint}/{variant}/"
    seen, flagged = set(), 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["LastModified"] < since or not obj["Key"].endswith(".jsonl"):
                continue
            body = s3.get_object(Bucket=bucket, Key=obj["Key"])["Body"].read().decode()
            for line in body.splitlines():
                if not line.strip():
                    continue
                cap = json.loads(line)["captureData"]
                payload = cap["endpointInput"]["data"].strip()
                if payload in seen:
                    continue
                seen.add(payload)
                score = float(cap["endpointOutput"]["data"].strip().split(",")[0])
                if score >= cutoff:
                    flagged += 1
    return flagged, len(seen)


def seven_day_ratio(cw, endpoint: str, today: float) -> float:
    end = dt.datetime.now(dt.timezone.utc)
    pts = cw.get_metric_statistics(
        Namespace=NAMESPACE, MetricName="ChurnAlertVolume",
        Dimensions=[{"Name": "EndpointName", "Value": endpoint}],
        StartTime=end - dt.timedelta(days=7), EndTime=end,
        Period=86400, Statistics=["Maximum"])["Datapoints"]
    history = [p["Maximum"] for p in pts]
    if not history:
        return 1.0                     # no history yet: no basis for a drop
    avg = statistics.mean(history)
    return today / avg if avg else 1.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--job", default=None, help="Processing job name; default = latest")
    ap.add_argument("--endpoint", default="northstar-churn-prod")
    ap.add_argument("--variant", default="champion")
    # Top-decile cutoff: the 90th percentile of champion scores measured on the
    # 2026-12-01 capture window (710 distinct customers, p90 = 0.658). The
    # retention campaign contacts the top 10%, so that is what an "alert" is.
    ap.add_argument("--cutoff", type=float, default=0.658,
                    help="Score at or above which a customer counts as a churn alert")
    ap.add_argument("--lookback-hours", type=int, default=24)
    ap.add_argument("--region", default="us-east-1")
    args = ap.parse_args()

    s3 = boto3.client("s3", region_name=args.region)
    cw = boto3.client("cloudwatch", region_name=args.region)

    job = args.job or latest_job(s3, args.bucket)
    v = read_violations(s3, args.bucket, job)
    if v.get("underpowered_window"):
        print(f"WARNING: {job} window is underpowered "
              f"({v['captured_records']} records); publishing anyway, but do not act on it")

    volume, scored = count_alerts(s3, args.bucket, args.endpoint, args.variant,
                                  args.cutoff, args.lookback_hours)
    ratio = seven_day_ratio(cw, args.endpoint, volume)

    dims = [{"Name": "EndpointName", "Value": args.endpoint}]
    now = dt.datetime.now(dt.timezone.utc)
    data = [
        ("DriftDetected", 1.0 if v["drift_detected"] else 0.0, "Count"),
        ("DriftViolationCount", float(v["violation_count"]), "Count"),
        ("ChurnAlertVolume", float(volume), "Count"),
        ("ChurnAlertVolumeVs7dAvg", round(ratio, 4), "None"),
    ]
    cw.put_metric_data(Namespace=NAMESPACE, MetricData=[
        {"MetricName": n, "Dimensions": dims, "Timestamp": now, "Value": val, "Unit": u}
        for n, val, u in data])

    print(f"job {job}: drift_detected={v['drift_detected']} "
          f"violations={v['violation_count']} captured_records={v['captured_records']}")
    print(f"{args.variant}: {scored} distinct scored in last {args.lookback_hours} h, "
          f"{volume} at score >= {args.cutoff}")
    for n, val, _ in data:
        print(f"  put {NAMESPACE} {n} = {val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
