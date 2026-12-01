# NorthStar Alert Architecture (Lab 6 Task 3)

Covers the churn prediction endpoint (`northstar-churn-prod`), the Lab 2 data pipeline that feeds
it, and the offer-generation system that consumes churn scores. The CloudWatch alarms marked
**TF** are implemented in `monitoring/alerts/main.tf`; the others are specified here for the
systems that are not deployed in this account.

Units: every `ModelLatency` threshold is in **microseconds**, as CloudWatch emits it (200 ms =
`200000`, 500 ms = `500000`). Every alarm name contains `northstar`.

## 1. Severity tiers and escalation

| Tier | Meaning | Escalation action | Response SLA | Implemented as |
|---|---|---|---|---|
| **P1** | Customer-facing outage: churn or offer scores cannot be served | **Wake on-call ML engineer and page the ML platform manager** | Ack 5 min | SNS `northstar-alerts-p1` → pager (both rotations) |
| **P2** | Severe degradation, SLO burning fast | **Page on-call ML engineer** | Ack 15 min | SNS `northstar-alerts-p2` → pager (on-call only) |
| **P3** | Degradation or risk, no immediate customer impact | **Slack `#northstar-ml-alerts` + ticket** | Next business day (4 business hours) | SNS `northstar-alerts-p3` → Slack webhook + ticket |
| **P4** | Trend or business signal for review | **Ticket only** | Weekly triage | SNS `northstar-alerts-p4` → ticket queue |

Escalation beyond the tier: an unacknowledged P2 escalates to P1 after 15 minutes; a P3 open for
more than 2 business days goes to the ML Lead's weekly review. Roles, not individuals, own each rotation.

## 2. Alerts

| # | Alert | Layer | Signal | Threshold and evaluation | Tier | Status |
|---|---|---|---|---|---|---|
| 1 | `northstar-endpoint-5xx` | Application | `AWS/SageMaker` `Invocation5XXErrors`, Sum, champion | > 5 per minute in 2 of 3 one-minute periods | **P1** | TF |
| 2 | `northstar-offer-api-unavailable` | Application (offer system) | Offer API success rate (5-minute synthetic check) | < 95% for 2 consecutive checks | **P1** | Spec (not deployed) |
| 3 | `northstar-latency-p95-critical` | Application | `ModelLatency` p95, champion | > `500000` µs for 5 of 5 one-minute periods | **P2** | TF |
| 4 | `northstar-weekly-scores-late` | Business | Weekly score file for the retention campaign | Not landed by Monday 05:00 ET (1 h before the 6 AM deadline) | **P2** | Spec |
| 5 | `northstar-churn-latency-p95` | Application | `ModelLatency` p95, champion | > `200000` µs in 3 of 5 one-minute periods | **P3** | TF |
| 6 | `northstar-endpoint-cpu` | Infrastructure | `/aws/sagemaker/Endpoints` `CPUUtilization`, Average, champion | > 160 for 3 consecutive 5-minute periods | **P3** | TF |
| 7 | `northstar-glue-job-failed` | Pipeline | EventBridge rule `northstar-glue-job-failed` (`Glue Job State Change` → `FAILED`/`ERROR`/`TIMEOUT`), `AWS/Events` `TriggeredRules` | ≥ 1 in 5 minutes | **P3** | TF |
| 8 | `northstar-drift-detected` | Model | `NorthStar/ChurnModel` `DriftDetected`, Maximum (published by `monitoring/publish_metrics.py`) | ≥ 1 (any PSI > 0.2 or KS p < 0.05 in the Evidently run) | **P3** (via composite) | TF |
| 9 | `northstar-churn-volume-drop` | Business | `NorthStar/ChurnModel` `ChurnAlertVolumeVs7dAvg`, Minimum | < 0.7 (volume down > 30% vs 7-day average) | **P4** (via composite) | TF |
| 10 | `northstar-churn-rollback-latency` | Application (canary) | `ModelLatency` p95, canary | > `200000` µs for 2 one-minute periods | **P2** | Created by `deployment/configs/canary_deploy_realtime.py`; drives the canary rollback |

Distribution: 2 × P1, 3 × P2, 4 × P3, 1 × P4. Only customer-facing outages wake people at night.

Design notes:

- **CPU "80%".** `CPUUtilization` is the sum across vCPUs, so the range is 0–200% on the 2-vCPU
  `ml.t2.medium`. We read the Task 1 threshold "CPU > 80%" as 80% of the **whole machine** =
  `160`. Three 5-minute periods are required because the first datapoint after `InService` is not a
  real measurement (1,101% was observed on the reference run).
- **Latency evaluation periods.** The first call after a deploy takes ~24,000 µs. No latency alarm
  uses a single period, so our own deploys cannot trip them.
- **Glue.** Task metrics (`numFailedTasks`) missed a driver failure on the reference run, so the
  pipeline alert is on the job state-change event, which is what "CloudWatch Events" means in the
  Task 1 table.
- **7-day average in week one.** `publish_metrics.py` computes the ratio from the last 7 days of
  `ChurnAlertVolume`. With less history it uses what exists (ratio 1.0 on the first day), and the
  alarm treats missing data as `notBreaching`, so a new deployment cannot page on an empty history.
- **Observer vs executor identities.** Two roles touch monitoring and they are not interchangeable.
  `northstar-dev-ModelMonitor` is the **observer**: read-only, no S3 write, no ECR pull; humans and
  automation that *watch* use it. `northstar-dev-ModelMonitorExecution` is the **executor**: the
  Evidently processing job runs as it, pulls the sklearn image from ECR, reads `datacapture/` and
  `monitoring/`, and writes reports only under `monitoring/`. It has no CloudWatch write; drift
  metrics are published from the operator's laptop by `publish_metrics.py`. Handing the observer
  role to the job fails minutes in as an opaque `ProcessingJobStatus: Failed`.

## 3. Suppression rules

| Rule | Condition | Suppresses | Implemented as |
|---|---|---|---|
| **S1 — Pipeline failure** | `northstar-glue-job-failed` is in `ALARM`, and for 2 hours after it clears (the re-run window) | `northstar-drift-detected`, `northstar-churn-volume-drop` | TF: composite alarm `northstar-model-layer-composite` = `ALARM(drift) OR ALARM(volume-drop)` with `actions_suppressor = northstar-glue-job-failed`, `extension_period = 7200`. The two member alarms carry no actions of their own, so they notify only through the composite |
| **S2 — Scheduled retraining window** | Sunday 22:00 to Monday 04:00 ET, while the weekly retrain and re-score runs before the Monday 6 AM campaign | `northstar-drift-detected`, `northstar-churn-volume-drop` | Spec: the retraining pipeline publishes `NorthStar/ChurnModel` `RetrainingInProgress = 1` at start and `0` at end; an alarm on it is added as a second suppressor of the composite |
| **S3 — Deployment in progress** | 15 minutes after any `update-endpoint` or weight shift | `northstar-churn-latency-p95`, `northstar-endpoint-cpu` | Spec: the deploy script disables actions on both alarms (`disable-alarm-actions`) and re-enables them 15 minutes after `InService`. P1/P2 alarms are never suppressed by a deploy |

Why S1 matters: when the feature job fails, the endpoint scores stale or partial features. The
drift run then reports drift and the business volume shifts, so one root cause would page three
times. S1 pages the root cause (Glue, P3) once.

## 4. Teardown

`terraform destroy` in `monitoring/alerts/` removes everything above (alarms, composite alarm,
SNS topics, EventBridge rule and target). Run it **before** `scripts/teardown-lab6.sh`, which deletes
only metric alarms whose names contain `northstar` and does not see composite alarms, SNS topics or
EventBridge rules.
