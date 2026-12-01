#!/usr/bin/env bash
# collect-usage-lab6.sh
# Record what Lab 6 actually consumed, BEFORE teardown: Glue job runs are
# deleted with the jobs, and Lab 7's unit economics must be built from
# measured usage x published rate. Writes docs/lab6-usage-log.txt.
#
# Usage (Git Bash, repo root): bash scripts/collect-usage-lab6.sh
set -uo pipefail
export MSYS_NO_PATHCONV=1
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
EP="${ENDPOINT_NAME:-northstar-churn-prod}"
OUT=docs/lab6-usage-log.txt
aws () { command aws "$@" --region "$REGION" | tr -d '\r'; }

{
  echo "Lab 6 measured usage - captured $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo
  echo "== Glue job runs (ExecutionTime s, DPUSeconds, MaxCapacity, state) =="
  for j in northstar-dev-transform northstar-dev-feature-engineer; do
    aws glue get-job-runs --job-name "$j" \
      --query 'JobRuns[].[JobName,StartedOn,CompletedOn,ExecutionTime,DPUSeconds,MaxCapacity,JobRunState]' --output text
  done
  echo
  echo "== Glue crawler =="
  aws glue get-crawler-metrics --crawler-name-list northstar-dev-raw-crawler \
    --query 'CrawlerMetricsList[].[CrawlerName,LastRuntimeSeconds,MedianRuntimeSeconds]' --output text
  echo
  echo "== Processing jobs (Evidently): instance, status, billed seconds incl. failures =="
  for j in $(aws sagemaker list-processing-jobs --name-contains nsc-evidently \
               --query 'ProcessingJobSummaries[].ProcessingJobName' --output text); do
    aws sagemaker describe-processing-job --processing-job-name "$j" \
      --query '[ProcessingJobName,ProcessingResources.ClusterConfig.InstanceType,ProcessingJobStatus,ProcessingStartTime,ProcessingEndTime]' --output text
  done
  echo
  echo "== Endpoint (created, instance type x variants) =="
  aws sagemaker describe-endpoint --endpoint-name "$EP" \
    --query '[EndpointName,CreationTime,EndpointStatus]' --output text
  CFG=$(aws sagemaker describe-endpoint --endpoint-name "$EP" --query EndpointConfigName --output text)
  aws sagemaker describe-endpoint-config --endpoint-config-name "$CFG" \
    --query 'ProductionVariants[].[VariantName,InstanceType,InitialInstanceCount]' --output text
  echo
  echo "== Endpoint invocations per variant (Sum over the session) =="
  S=$(python -c 'import datetime as d; print((d.datetime.now(d.timezone.utc)-d.timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ"))')
  E=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  for v in champion canary; do
    echo "$v: $(aws cloudwatch get-metric-statistics --namespace AWS/SageMaker --metric-name Invocations \
      --dimensions Name=EndpointName,Value=$EP Name=VariantName,Value=$v \
      --start-time $S --end-time $E --period 43200 --statistics Sum --query 'Datapoints[].Sum' --output text)"
  done
  echo
  echo "== Training jobs (none expected: training runs locally) =="
  aws sagemaker list-training-jobs --creation-time-after "$S" --query 'TrainingJobSummaries[].TrainingJobName' --output text
  echo
  echo "== Custom metrics and alarms =="
  aws cloudwatch list-metrics --namespace NorthStar/ChurnModel --query 'Metrics[].MetricName' --output text
  aws cloudwatch describe-alarms --query 'length(MetricAlarms[?contains(AlarmName,`northstar`)])' --output text
} 2>&1 | tee "$OUT"
