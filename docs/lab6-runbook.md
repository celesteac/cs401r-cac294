# Lab 6 — NorthStar Churn Model: Drift Plan, SLOs, and Runbooks

Scope: the churn prediction endpoint `northstar-churn-prod` (two variants, `champion` and `canary`,
data capture on) and the Lab 2 pipeline that feeds it. Alert names refer to
`monitoring/alerts/alerts.md`; metric names refer to the `NorthStar-AI-Platform` dashboard
(`monitoring/dashboards/northstar-dashboard.json`). Every `ModelLatency` value is in
**microseconds**, as CloudWatch emits it.

---

## 1. Drift Detection Plan

### 1.1 Drift types most likely for this domain

Ranked by how likely they are to hit the NorthStar churn model:

1. **Data drift (most frequent).** The inputs are purchase-behaviour aggregates, and NorthStar's
   purchase behaviour moves on a calendar:
   - **Holiday promotions (Black Friday through December).** POS transactions carry a
     `promotion_code`; promotion weeks inflate `purchase_frequency_30d`, `avg_order_value` and
     `total_spend_90d`, then January deflates them. An all-year baseline will read the holiday
     peak as drift every year.
   - **Catalog refresh.** The PIM holds 12,000 active SKUs and updates daily. New categories or
     discontinued lines move `category_diversity_score` and `avg_basket_size_6m` without any change
     in loyalty.
   - **Channel shift.** Clickstream (about 90,000 events/hour at peak) grows faster than in-store
     POS volume, so `online_to_store_ratio` trends upward. Store closures and remodels (Store
     Operations System, manual entry) shift regional purchase features abruptly.
2. **Concept drift (most dangerous).** The relationship between behaviour and churn changes.
   - **Economic shifts:** when household budgets tighten, a 45-day purchase gap means less than it
     did, because loyal customers also buy less often.
   - **The retention campaign itself:** NorthStar contacts the top 10% every week, and customers
     who take the offer stay *because* they were flagged. Over time this changes the
     score-to-outcome relationship the model learned.
   
   Concept drift cannot be seen in the inputs, and the label that would reveal it arrives 90 days
   late (section 1.3).
3. **Model degradation (the consequence of both).** The model was trained on one fixed window. As
   data and concept drift accumulate, Recall@10% decays toward the recency-only baseline. It is
   measured by the prediction-quality SLO (section 2) with a 90-day lag.

### 1.2 Statistical tests per feature

Baseline window: the Lab 2 training feature set, all customers in `features/customers/`
(one row per customer, the 11 features the endpoint receives), exported to
`monitoring/baseline/baseline.csv` and uploaded to `s3://<bucket>/monitoring/baseline/`.
Comparison window: one variant's captured requests (`champion`, which carries about 90% of traffic),
deduplicated, with a minimum of **500** distinct one-row requests. A smaller window is flagged
`underpowered_window` and not acted on. This table is identical to `DRIFT_PLAN` in
`monitoring/evidently_drift.py`.

| Feature | Test | Threshold | Drift when | Why this test |
|---|---|---|---|---|
| `days_since_last_purchase` | PSI | 0.2 | PSI > 0.2 | #1 feature by gain in the deployed model (76.9); the recency-only baseline alone reaches AUC 0.72. PSI is a binned distance that does not grow with window size, and 0.2 is the conventional "significant shift" line |
| `purchase_frequency_180d` | PSI | 0.2 | PSI > 0.2 | #2 by gain (70.5). Long look-back, so a shift here means a sustained change in purchasing, not one promotion week |
| `purchase_frequency_30d` | PSI | 0.2 | PSI > 0.2 | #3 by gain (44.8). Short look-back, the first feature to move in a promotion week |
| `avg_order_value` | KS | 0.05 | p-value < 0.05 | Secondary signal for holiday promotions and catalog price changes. KS p-values shrink as the window grows, so this is a sensitive early warning, not a page |
| `category_diversity_score` | KS | 0.05 | p-value < 0.05 | Secondary signal for catalog refresh (new or discontinued categories) |

The three PSI features are the top 3 features by XGBoost gain in the deployed model (registry
version 10) and are monitored at alert level (P3, `northstar-drift-detected`).
PSI is a statistic that rises with drift; Evidently reports KS as a p-value that falls with drift.
`drift_direction()` applies the right comparison per method and raises an error for any method it
does not know, so a mixed plan cannot silently invert KS.

**Seasonal handling.** In production, the November–December windows would be compared against the
previous year's holiday window, not the all-year baseline. In the lab, one baseline is used.

### 1.3 Concept drift detection before the 90-day label exists

The churn label is observable only after the 90-day holdout window, so recall on today's
predictions is unknown for about 13 weeks. Two proxies are used in the meantime:

| Proxy | How it is measured | Lag |
|---|---|---|
| **Prediction-score distribution shift** (primary) | PSI of the captured `endpointOutput` scores for the week against the scores the model produced on the baseline set. Alert if PSI > 0.2 **while the input PSI on all three top features stays < 0.1**: the scores moved but the inputs did not, which is the signature of a changed relationship or a broken model artifact rather than a changed population | **Same day**, computed in every drift run |
| **Early inactivity of flagged customers** (secondary) | Share of last cycle's top-decile customers with no purchase in the 30 days after scoring, compared with the same share for the cohort the model was validated on. A drop means flagged customers are not actually leaving; a rise in unflagged customers going inactive means the model is missing churners | **30 days** |

Neither proxy proves concept drift. A score shift can also come from a feature-pipeline bug, which
is why the Glue job-failure alert suppresses drift alerts (`monitoring/alerts/alerts.md`). A sustained
proxy signal triggers an early, smaller labelled evaluation as soon as the first 90-day cohort
matures. It does not trigger automatic retraining.

---

## 2. Service Level Objectives

Month = 30 days = 43,200 minutes. The SLO is a monthly promise spent down as an error budget. The
alert thresholds in `monitoring/alerts/alerts.md` are the points where a human is paged. They are
deliberately different numbers: steady-state p95 is about 4,100 µs, so the 200 ms latency alert sits
far above the 20 ms SLO.

| SLO | Target | SLI (Good Events / Total Events) | Error Budget | Deployment Freeze Trigger |
|---|---|---|---|---|
| Availability | 99.5% | Successful predictions / total requests (`Invocations` − `Invocation5XXErrors`) / `Invocations`, per minute | **0.5% = 216 minutes/month** of unavailability (≈ 5,000 failed requests per 1,000,000) | Freeze all non-emergency deploys when **≥ 108 min (50%)** of the budget is consumed in any rolling 7 days, or when **< 54 min (25%)** remains in the month. Lifted when the 7-day burn rate is back below 1× or the month resets |
| Latency (p95) | < 20 ms (`ModelLatency` ≤ `20000`) | Requests completing < 20 ms / total requests, observed as 5-minute windows whose p95 `ModelLatency` ≤ `20000` µs | **1% of 5-minute windows = 86 windows ≈ 432 minutes/month** with p95 > 20 ms. Each deploy's cold start (~24,000 µs) costs about one window, so 10 deploys use about 50 of the 432 minutes | Freeze deploys (rollbacks still allowed) when the burn rate is **> 2× for 1 hour** (budget gone in under 15 days), or when **< 108 min (25%)** of the month's budget remains |
| Prediction Quality | Recall@10% ≥ 0.25 on weekly sample | Weekly samples passing / total weekly samples. Each week, Recall@10% is computed for the cohort scored 90 days earlier, now that its label has matured | **1 failing week per rolling quarter** (12 of 13 weeks must pass, ≈ 92%; ≈ 0.33 failing weeks/month) | **One** failing week freezes model promotions (infrastructure fixes still allowed) until a retrained candidate passes the Lab 4 gates on fresh data. **Two consecutive** failing weeks roll back to the last Approved registry version |
| Fairness | Recall gap across loyalty tiers ≤ 10pp | Weeks within fairness threshold / total weeks. Gap = max − min Recall@10% across Bronze, Silver, Gold and Platinum, on the same matured weekly cohort, counting only tiers with ≥ 30 positives | **1 breaching week per rolling quarter** | **Any** breaching week freezes model promotions and opens a review with the Chief Privacy Officer. A gap **> 15pp** in a single week rolls back to the last Approved version |

Notes on measurement:

- **Prediction quality and fairness look 90 days into the past.** A failing week reports on
  predictions made a quarter ago. The concept-drift proxies in section 1.3 are the leading
  indicators for these two SLOs.
- **Why 0.25.** With about 22% positives, scoring only the top 10% caps Recall@10% near 0.45. The
  Lab 4 promotion gate is ≥ 0.25. An SLO above the gate would put the model in breach on the day it
  shipped.
- **Fairness data.** `loyalty_tier` is not one of the 11 model inputs. The weekly evaluation joins
  it from the CRM customer record on `customer_id`.
- **The fairness SLO is in breach at launch, and we report it.** The deployed model's holdout slice
  evaluation gives Recall@10% of 0.429 for Bronze, 0.251 for Silver and 0.145 for Gold (Platinum
  has 24 positives, below the 30-positive minimum), a **28pp** gap. Part of the gap is structural:
  Bronze customers churn far more often, so they fill more of a global top decile. The freeze
  trigger therefore applies from day one: no further model promotions until a candidate brings the
  gap within 10pp, for example by per-tier score calibration or per-tier contact quotas. Reported
  to the Chief Privacy Officer as an open item.
- **Deploys spend latency budget on purpose.** Every rollout's first call breaches 20 ms. That is
  the mechanism by which the latency error budget limits deployment frequency.

---

## Runbook: Data Drift Detected (PSI > 0.2 on `days_since_last_purchase`)

### Detection
- Alert `northstar-drift-detected` (P3): `NorthStar/ChurnModel` `DriftDetected` (Maximum) ≥ 1,
  published by `monitoring/publish_metrics.py` after each Evidently run. This runbook applies when
  the violation in `drift_violations.json` names `days_since_last_purchase` with PSI > 0.2.
- Secondary signals that confirm the failure:
  - `drift_violations.json` → `captured_records` ≥ 500 and `underpowered_window: false`. A small
    window manufactures drift.
  - Other features also drifted (`purchase_frequency_30d`, `avg_order_value`): a real population
    shift moves several features at once.
  - `ChurnAlertVolume` moved in the same run. If recency shifted but alert volume did not, the shift
    is in a range the model does not score as high risk.
  - No `northstar-glue-job-failed` alarm in the last 24 hours. Stale features look like drift.

### Triage (< 5 minutes)
- Step 1: Download the run's summary and check it is trustworthy:
  `aws s3 cp s3://northstar-dev-data-<account>/monitoring/reports/<job>/drift_violations.json -` and
  confirm `captured_records` ≥ 500, `underpowered_window` false, and read the job log's
  `dropped N duplicate payload(s)` line to rule out test traffic.
- Step 2: Check the pipeline: `aws glue get-job-runs --job-name northstar-dev-feature-engineer
  --query 'JobRuns[:3].[StartedOn,JobRunState]' --output text`. A `FAILED` or old last run means the
  features are stale. Switch to the Glue job-failure path instead of treating this as drift.
- Step 3: Check the calendar: a promotion week, holiday period, or catalog refresh explains a
  recency shift that is real but expected.

### Containment Options
- **Option A — Graceful degradation: freeze the campaign list on last week's scores.** The weekly
  retention campaign uses the previous, pre-drift top-decile list (or the Lab 3 recency baseline
  ranking, `churn_risk_score`, if last week is also suspect) until the drift is explained. The
  endpoint keeps serving. Choose this when the shift is unexplained and Monday's 6 AM ET campaign
  deadline is near: the business keeps running on a known-good list instead of stopping.
- **Option B — Accept and annotate.** If triage ties the shift to a known event (holiday
  promotion, catalog refresh), record it in the incident ticket, keep the current scores, and add a
  seasonal-baseline item to the backlog. Choose this when secondary signals show a calendar-driven
  population shift and the prediction-quality proxy (section 1.3) is unchanged.
- **Option C — Retrain.** Retrain on a window that includes the new distribution, run the Lab 4
  gates, have the ML Lead approve the new registry version, and deploy it as a 10% canary. Choose
  this when drift persists across two consecutive runs without an explaining event.

### Escalation
- Trigger for escalating beyond on-call: drift on **≥ 3 features** in the same run, **or** drift
  persisting across **2 consecutive** runs, **or** the score-distribution proxy (PSI > 0.2 on scores)
  firing at the same time.
- Who is paged: ML Lead (model owner). The VP of Marketing is informed if the Monday campaign list
  is held back (Option A).
- SLA for response: acknowledge within **4 business hours** (P3); decision on Options A–C before the
  next Monday 6 AM ET scoring run.

### Resolution Verification
- The next Evidently run with `captured_records` ≥ 500 and `underpowered_window: false` reports
  `drift_detected: false` (PSI on `days_since_last_purchase` ≤ 0.2).
- `DriftDetected` = 0 on the dashboard and alarm `northstar-drift-detected` back in `OK`.
- If retrained: the new version passes Recall@10% ≥ 0.25 on its holdout before promotion.

### Post-Incident Actions
- Within 24 hours: write an incident note (run ID, features and values, cause, option chosen),
  update `DRIFT_PLAN` or the baseline if the shift is the new normal, and open a ticket for any
  pipeline fix found in triage.
- Postmortem required: **yes** if the campaign list was held back (Option A), if a retrained model
  was promoted, or if the drift came from a pipeline defect. Otherwise no; the incident note is
  enough.

---

## Runbook: Inference Latency Spike (p95 > 500 ms, `ModelLatency` > `500000` for > 5 minutes)

### Detection
- Alert `northstar-latency-p95-critical` (P2): `AWS/SageMaker` `ModelLatency`, extended statistic
  p95, `EndpointName=northstar-churn-prod`, `VariantName=champion`, > `500000` µs for 5 consecutive
  1-minute periods. (The 200 ms warning alarm `northstar-churn-latency-p95` fires first.)
- Secondary signals that confirm the failure:
  - `CPUUtilization` and `MemoryUtilization` on the same variant (`/aws/sagemaker/Endpoints`). CPU
    is a per-core sum: 160 = 80% of a 2-vCPU instance.
  - `Invocation5XXErrors` and `Invocations` per variant: errors plus latency means the instance is
    failing; a jump in `Invocations` means load.
  - Whether a deploy happened in the last 15 minutes. One ~24,000 µs cold-start call is expected;
    five minutes over 500 ms is not.

### Triage (< 5 minutes)
- Step 1: `aws sagemaker describe-endpoint --endpoint-name northstar-churn-prod --query
  '{S:EndpointStatus,V:ProductionVariants[].[VariantName,CurrentWeight,CurrentInstanceCount]}'`.
  Check whether the endpoint is `Updating` and whether the slow variant is the canary.
- Step 2: Compare p95 per variant on the dashboard latency widget. Only the canary is slow → bad
  new model; both are slow → load or infrastructure.
- Step 3: Check CPU and `Invocations`. Sustained CPU > 160 with rising invocations means
  `ml.t2.medium` is out of burst credits or overloaded.

### Containment Options
- **Option A — Roll the canary back.** `bash deployment/configs/rollback-action.sh` sets the canary
  to weight 0 (about 90 seconds, no dropped requests; the canary instance keeps billing until it is
  deleted). Choose this when only the canary is slow.
- **Option B — Add capacity.** Increase the champion's instance count with
  `update-endpoint-weights-and-capacities`, or roll a config on a non-burstable `ml.m5.large`
  (quota available; burstable types cannot be auto-scaling targets). Choose this when both variants
  are slow under load or CPU credits are exhausted.
- **Option C — Graceful degradation: serve last-known scores.** The offer system, which needs a
  score inside its 2-second budget, reads each customer's most recent weekly score from the last
  batch run instead of calling the endpoint, until the endpoint recovers. The weekly campaign is
  unaffected because its scores are produced on Monday. Choose this when the endpoint cannot be
  brought under 500 ms within 15 minutes.

### Escalation
- Trigger for escalating beyond on-call: not contained within **30 minutes**, **or**
  `Invocation5XXErrors` > 1% of invocations at the same time, **or** the availability SLO's 7-day
  freeze trigger is reached.
- Who is paged: the ML platform manager, and the VP of Technology if customer-facing offers fall
  back to Option C for more than an hour.
- SLA for response: on-call acknowledges within **15 minutes** (P2); the manager within **30
  minutes** of escalation.

### Resolution Verification
- Alarm `northstar-latency-p95-critical` and the 200 ms warning `northstar-churn-latency-p95` are
  both in `OK`.
- p95 `ModelLatency` back under `200000` µs, near the ~4,100 µs steady state, for **15 consecutive
  minutes**, with `Invocation5XXErrors` = 0 over the same period.
- If Option C was used, the offer system is calling the endpoint again (its fallback counter stops
  increasing).

### Post-Incident Actions
- Within 24 hours: incident note with the timeline, the variant involved, the option chosen, and
  how much of the latency and availability error budgets was consumed; ticket for the root cause
  (model change, instance type, load).
- Postmortem required: **yes**. Any P2 that breached 500 ms for more than 5 minutes needs one, as
  does any incident consuming more than 25% of a monthly error budget.
