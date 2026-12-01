#!/usr/bin/env bash
# lab7-rate-card.sh - Lab 7 Task 2a: pull the published rate for every
# resource the NorthStar platform used, from the AWS Price List API.
# Writes docs/lab7-rate-card.txt: the exact command, then every returned price
# dimension (usagetype, unit, USD, description) for each line item.
#
# --region us-east-1 selects the pricing API ENDPOINT (it only exists in
# us-east-1 and ap-south-1); the regionCode filter selects WHAT is priced.
#
# Usage (Git Bash, repo root): bash scripts/lab7-rate-card.sh
set -uo pipefail
export MSYS_NO_PATHCONV=1
OUT=docs/lab7-rate-card.txt
PY=$(command -v python || command -v python3)

dims () {  # print usagetype / unit / USD / description for each OnDemand dimension
  "$PY" -c '
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    for item in line.split("\t"):
        p = json.loads(item)
        ut = p["product"]["attributes"].get("usagetype", "")
        for t in p["terms"].get("OnDemand", {}).values():
            for d in t["priceDimensions"].values():
                unit, usd, desc = d["unit"], d["pricePerUnit"]["USD"], d["description"]
                print(f"    usagetype={ut}  unit={unit}  USD={usd}")
                print(f"    description: {desc}")'
}

price () {  # $1 label, $2 service code, rest: Field=Value filters
  local label=$1 svc=$2; shift 2
  local f=() kv
  for kv in "$@"; do f+=("Type=TERM_MATCH,Field=${kv%%=*},Value=${kv#*=}"); done
  echo
  echo "== ${label}"
  echo "\$ aws pricing get-products --service-code ${svc} --region us-east-1 \\"
  printf "    --filters"; printf " '%s'" "${f[@]}"; echo " --query PriceList --output text"
  aws pricing get-products --service-code "$svc" --region us-east-1 \
    --filters "${f[@]}" --query PriceList --output text | tr -d '\r' | dims
}

{
  echo "Lab 7 rate card - AWS Price List API, us-east-1"
  echo "Pulled: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  price "SageMaker real-time hosting ml.t2.medium (Labs 5-6 endpoint, per variant)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-Host:ml.t2.medium
  price "SageMaker real-time hosting ml.m5.large (non-burstable alternative)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-Host:ml.m5.large
  price "SageMaker Batch Transform ml.m5.large (Task 2d optimization)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-Tsform:ml.m5.large
  price "SageMaker Processing ml.t3.medium (Evidently drift job)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-Processing:ml.t3.medium
  price "SageMaker Training ml.m5.large (if training moved off the laptop)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-Train:ml.m5.large
  price "Feature Store read request units (online read per prediction)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-FeatureStore:ReadRequestUnits
  price "Feature Store write request units (weekly ingestion)" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-FeatureStore:WriteRequestUnits
  price "Feature Store online storage" \
    AmazonSageMaker regionCode=us-east-1 usagetype=USE1-FeatureStore:TimedAndPITRStorage
  price "Glue ETL job DPU-hour (Glue 4.0 jobs: transform, feature-engineer)" \
    AWSGlue regionCode=us-east-1 usagetype=USE1-ETL-DPU-Hour
  price "Glue crawler DPU-hour" \
    AWSGlue regionCode=us-east-1 usagetype=USE1-Crawler-DPU-Hour
  price "CloudWatch custom metric (TRAP: four tiers returned; we publish ~4 metrics, so first-10,000 tier)" \
    AmazonCloudWatch regionCode=us-east-1 usagetype=CW:MetricMonitorUsage
  price "CloudWatch standard alarm" \
    AmazonCloudWatch regionCode=us-east-1 usagetype=CW:AlarmMonitorUsage
  price "S3 Standard storage" \
    AmazonS3 regionCode=us-east-1 usagetype=TimedStorage-ByteHrs storageClass="General Purpose"
  price "NAT gateway hour (Lab 2 VPC)" \
    AmazonEC2 regionCode=us-east-1 usagetype=NatGateway-Hours
} 2>&1 | tee "$OUT"
