# Lab 7 — NorthStar AI Platform: Metrics, Unit Economics and Business Value

**Sources used throughout.** Model figures are my own Lab 6 measurements (registry v10, holdout of
3,000 customers, 2026-12-01: AUC 0.7885, recency-only baseline 0.7306, Precision@10% 0.730,
Recall@10% 0.3318, p95 latency 4,746 µs). They differ from the reference v4 figures (Recall@10%
0.3106) because the model and training run are mine. Usage comes from `docs/lab6-usage-log.txt` and
`docs/lab7-cost-explorer.txt` (Cost Explorer, `UsageQuantity`). Rates come from
`docs/lab7-rate-card.txt` (Price List API, pulled 2026-12-01), except Bedrock tokens (Bedrock pricing
page, read 2026-12-01). Every dollar in Section 2 is reproduced by `scripts/lab7_cost_model.py`,
which writes `docs/lab7-cost-model.csv`.

**Two populations, kept apart.** Business math uses the case: 2.1M active customers, 18% annual
churn, $340 lifetime value (2.1M × 0.18 × $340 = $128.5M). Model math uses the measured dataset:
22.0% churners in a 90-day label window. Where a calculation crosses from one to the other, the
bridging assumption is stated in a sentence starting **Bridge:**.

---

## 1. Metric Pyramid

**Systems.** (1) Churn prediction, deployed in Labs 5–6. (2) **Track C, the customer service
agent**: deployed and evaluated in Lab 3 on Bedrock AgentCore (Claude Haiku 4.5), torn down since,
and not in production.

Owners are roles from the NorthStar stakeholder table. Each decision is a threshold and the action
taken when it is crossed.

### 1.1 Churn prediction

| Layer | Metric | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| Model / System | Recall@10% | Churners in the top-scored 10% ÷ all churners, on the weekly cohort whose 90-day label has matured | Chief Data Officer | Weekly (90-day lag) | < 0.25 in any week → freeze promotions and retrain (Lab 6 SLO) |
| Model / System | p95 inference latency | CloudWatch `ModelLatency` p95, champion, in **microseconds** | VP of Technology | Per minute | > 200,000 µs (200 ms) in 3 of 5 min → P3 alert; > 500,000 µs for 5 min → P2, runbook B |
| Model / System | Recall gap across loyalty tiers | Max − min tier Recall@10% on the matured weekly cohort | Chief Privacy Officer | Weekly | > 10 pp → freeze promotions and open a review; > 15 pp → roll back |
| Model Output | Weekly alert volume | Customers with score ≥ 0.658, the measured top-decile cutoff (`ChurnAlertVolume`) | VP of Marketing | Daily | < 0.7 × 7-day average → P4 ticket; hold the campaign list if unexplained |
| Model Output | Score distribution shift | PSI of this week's scores vs the baseline scores (Evidently job) | Chief Data Officer | Daily | PSI > 0.2 with stable inputs → treat as possible concept drift; start an early labelled evaluation |
| Model Output | Top-decile loyalty-tier mix | Share of each tier in the contacted 10% | Chief Privacy Officer | Weekly | Any tier's share moves > 5 pp week over week → review before the campaign is sent |
| User Experience | Offer redemption rate | Offers redeemed within 14 days ÷ offers sent to the top decile (Loyalty Platform) | VP of Marketing | Weekly | < 6% (today's generic-offer rate) → review offer content; target 12% |
| User Experience | Campaign coverage | Top-decile customers actually contacted ÷ top-decile customers flagged | VP of Marketing | Weekly | < 95% → find the dropped contacts (consent, missing address) before the next send |
| User Experience | Opt-out / complaint rate | Unsubscribes and complaints ÷ contacted customers | Chief Privacy Officer | Weekly | > 1% → pause that offer variant |
| Business Outcome | 90-day retention lift | 90-day retention of contacted top-decile customers − retention of the randomized holdout | Chief Data Officer | Weekly cohorts, read 90 days later | Lift ≤ 0 for 2 consecutive cohorts → stop the campaign and redesign the offer |
| Business Outcome | Prevented-churn revenue | Incremental retained customers (from the lift) × $340 | CFO | Quarterly | < platform + offer cost for the quarter → decision to Hold or Redesign |
| Business Outcome | Annual churn rate | Active customers with no purchase in 12 months ÷ active customers | Chief Data Officer | Quarterly | Off the path to the agreed target → re-plan coverage or offer (Section 3) |

**Causal links (adjacent layers).**

| Link | Label | Why | Validating experiment |
|---|---|---|---|
| Recall@10% → weekly alert volume | **Validated** | Both computed from the same scored population (captured endpoint scores and labels) in the same weekly window by the existing Lab 6 pipeline | — |
| Score distribution shift → Recall@10% | **Assumed** | The shift is measured today; the recall it is supposed to predict is measured 90 days later | Correlate weekly score-PSI with the matured weekly recall over 13 weeks; validated if PSI > 0.2 precedes recall < 0.25 in most cases |
| Alert volume → offer redemption | **Assumed** | Scores live in the ML platform; redemption lives in the Loyalty Platform. No pipeline joins them by customer and week | Join campaign sends to redemption history by `customer_id`; compare redemption across score bands within the top decile for 8 weeks |
| Offer redemption → 90-day retention lift | **Assumed** | Redeemers may be customers who would have stayed anyway. Redemption is not retention | Randomized holdout: 10% of top-decile customers get no offer; compare 90-day retention after 90 days |
| 90-day retention lift → annual churn rate / revenue | **Assumed** | Lift from weekly cohorts has to be extrapolated to the year and to $340 per customer | Track holdout vs contacted cohorts for 12 months and compare their 12-month inactivity rates |

### 1.2 Customer service agent (Track C)

Volumes are from the case: 14,000 contacts a day, 62% routine (8,680 a day). Model figures are from
the Lab 3 evaluation (`docs/lab3-evidence/`).

| Layer | Metric | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| Model / System | Scenario pass rate | Passed ÷ total evaluation scenarios (happy path, adversarial, boundary, ambiguous); Lab 3 final run 6/6 | VP of Customer Experience | Every release | < 100% on adversarial or policy cases → block the release |
| Model / System | Policy-violation rate | Tool calls that should have been denied but ran (e.g. the split-credit bypass of the $50 cap) ÷ credit calls | Chief Privacy Officer | Daily | > 0 → disable `apply_loyalty_credit` and page on-call |
| Model / System | p95 response time | Session end − start; Lab 3 median 5.5 s | VP of Technology | Per minute | p95 > 10 s for 15 min → P2 |
| Model Output | Containment rate | Routine contacts closed by the agent without a human ÷ routine contacts routed to it | VP of Customer Experience | Daily | < 70% → review the top escalation reasons |
| Model Output | Escalation precision | Escalations a human confirms needed judgement ÷ escalations (Lab 3: 2 of 6 scenarios escalated, both expected) | VP of Customer Experience | Weekly | < 80% → tighten escalation rules |
| User Experience | CSAT on agent-handled contacts | Mean post-contact survey score | VP of Customer Experience | Weekly | > 0.3 points below human-handled CSAT → route that intent to humans |
| User Experience | Repeat contact within 7 days | Customers contacting again about the same issue ÷ agent-closed contacts | VP of Customer Experience | Weekly | > 15% → review that intent's answers |
| Business Outcome | Human handle hours avoided | Contained contacts × average human handle time | CFO | Monthly | < platform cost of the agent → Hold |
| Business Outcome | Cost per resolved contact | (Bedrock + runtime + allocated labor) ÷ contained contacts; Lab 3 measured $0.0098 per session | CFO | Monthly | > human cost per contact → Redesign |

**Causal links.**

| Link | Label | Why | Validating experiment |
|---|---|---|---|
| Scenario pass rate → containment rate | **Assumed** | 6 lab scenarios are not the production intent mix | Shadow mode: the agent drafts answers for 2 weeks of real routine contacts, humans grade them; compare to the pass rate |
| p95 response time → containment rate | **Validated** | Both come from the same session traces (`agent-traces.jsonl`, `agent-cost.csv`) for the same sessions | — |
| Containment → CSAT | **Assumed** | No survey is attached to agent sessions today | Randomize routine contacts 50/50 agent vs human for 4 weeks; compare CSAT |
| CSAT / repeat contact → handle hours avoided | **Assumed** | A contained contact that comes back saves nothing | Track 7-day repeat contacts for both arms of the same randomized test |

---

## 2. Unit Economics

### 2a. Rate card (Price List API, pulled 2026-12-01T03:52:52Z)

Full output with the exact commands: `docs/lab7-rate-card.txt`, produced by `bash scripts/lab7-rate-card.sh`.
The command pattern (`--region us-east-1` selects the pricing **endpoint**; `regionCode` selects what is priced):

```bash
aws pricing get-products --service-code AmazonSageMaker --region us-east-1 \
  --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' \
            'Type=TERM_MATCH,Field=usagetype,Value=USE1-Host:ml.m5.large' \
  --query PriceList --output text
```

| Resource I used | `usagetype` | Rate | `description` field, as returned |
|---|---|---|---|
| Real-time endpoint (Lab 5) | `USE1-Host:ml.m5.large` | $0.115/hr | "$0.115 per Hosting ml.m5.large hour in US East (N. Virginia)" |
| Real-time endpoint (Lab 6) | `USE1-Host:ml.t2.medium` | $0.056/hr | "$0.056 per Hosting ml.t2.medium hour in US East (N. Virginia)" |
| Evidently drift job | `USE1-Processing:ml.t3.medium` | $0.05/hr | "$0.05 per Processing ml.t3.medium hour in US East (N. Virginia)" |
| Batch Transform (2d) | `USE1-Tsform:ml.m5.large` | $0.115/hr | "$0.115 per BatchTransform Job ml.m5.large hour in US East (N. Virginia)" |
| Glue ETL jobs (Glue 4.0) | `USE1-ETL-DPU-Hour` | $0.44/DPU-hr | "$0.44 per Data Processing Unit-Hour for AWS Glue ETL job" |
| Glue crawler | `USE1-Crawler-DPU-Hour` | $0.44/DPU-hr | "$0.44 per Data Processing Unit-Hour for AWS Glue crawler" |
| Feature Store reads | `USE1-FeatureStore:ReadRequestUnits` | $0.25/M RRU | "$0.25 per million SageMaker Feature Store read request units in US East (N. Virginia)" |
| Feature Store writes | `USE1-FeatureStore:WriteRequestUnits` | $1.25/M WRU | "$1.25 per million SageMaker Feature Store write request units in US East (N. Virginia)" |
| Custom metrics | `CW:MetricMonitorUsage` | **$0.30**/metric-mo | "$0.30 per metric-month for the first 10,000 metrics - US East (Northern Virginia)" |
| NAT gateway | `NatGateway-Hours` | $0.045/hr | "$0.045 per NAT Gateway Hour" |

**The tier trap, observed.** `CW:MetricMonitorUsage` returned **four** dimensions: $0.30, $0.10,
$0.05 and $0.02. Only the `description` says which applies. NorthStar publishes 4 custom metrics,
so the first-10,000 tier ($0.30) is correct. Taking the $0.02 line would understate it 15×. S3
storage similarly returned three tiers; the first-50-TB rate ($0.023/GB-mo) applies.

**Bedrock (not in the Price List API).** Claude Haiku 4.5, read from the Bedrock pricing page on
2026-12-01, Anthropic → "Geo and In-region Cross-region Inference": **$1.10 per 1M input tokens,
$5.50 per 1M output tokens** (global cross-region: $1.00 / $5.00). The Lab 3 agent used the US geo
profile `us.anthropic.claude-haiku-4-5-20251001-v1:0`, so the geo rate applies. This is a stated
assumption, not a Price List figure.

**Cost Explorer cross-check (quantities only).** November 2026: 3.08 hr of `ml.m5.large` hosting,
0.1578 Glue ETL DPU-hr, 0.1128 crawler DPU-hr, 9,999 Feature Store WRU, 31 NAT hours. **Billed: $0.00
on every line.** Free tier absorbed it, which is why no dollar below comes from the invoice.

### 2b. Cost per 1,000 churn predictions at production scale

**Volume:** 2.1M customers scored daily × 30 days = **63,000,000 predictions/month = 63,000 thousands.**

**Pipeline scale factor (derived from the case).** Transactions per year = $3.2B × 72% ÷ $87 (store)
\+ $3.2B × 28% ÷ $112 (online) = 26.48M + 8.00M = **34.48M**. The lab pipeline processes 163,255
transactions covering 455 days (2025-04-01 to 2026-06-30). The same 455-day window at NorthStar scale
is 34.48M × 455/365 = **42.99M transactions per pass**. Scale factor = 42.99M ÷ 163,255 = **263×**.

| Component | Arithmetic | $/month | $ per 1,000 |
|---|---|---|---|
| Inference compute | Persistent endpoint as architected (champion + canary, 2 × `ml.m5.large`, non-burstable so it can auto-scale): 2 × 730 hr × $0.115 | $167.90 | 167.90 ÷ 63,000 = **$0.002665** |
| Amortized training | One Lab 4 CI training job measured 0.0494 hr on 10,000 customers (Cost Explorer `TrSpt:ml.m5.large`); × 210 for 2.1M customers = 10.37 hr × $0.115 = $1.19 per retrain; weekly retrain × 4.33 | $5.17 | 5.17 ÷ 63,000 = **$0.000082** |
| Feature Store online reads | 63.0M reads × $0.25/M | $15.75 | 15.75 ÷ 63,000 = **$0.000250** |
| Data pipeline, churn's share | Measured 578 DPU-s per lab pass (211 + 367; Nov 16 pass 568) = 0.1606 DPU-hr × 263 = 42.27 DPU-hr × $0.44 × 30 daily passes = $558.02; + weekly crawler 0.1128 DPU-hr × 4.33 × $0.44 = $0.22 (crawl cost follows files, not rows, so unscaled); ÷ 2 models that consume the feature table (churn and offer generation) | $279.12 | 279.12 ÷ 63,000 = **$0.004430** |
| **Total** | | **$467.94** | **$0.007428 → $0.007 per 1,000 predictions** |

- **Training is ~$0 on AWS today, and that is moved cost, not saved cost.** The Lab 6 model trains
  locally (`churn_training_skeleton.py --local-data-path`), so no AWS line exists. The cost moved to
  an engineer's laptop and time (counted in Section 2c labor). The $5.17 above is what the same
  retrain costs once it moves to SageMaker, so the per-prediction figure doesn't hide it.
- **Glue noise.** My two measured passes (568 and 578 DPU-s) sit above the handout's 380–502 range.
  At 380 DPU-s the pipeline share falls to $183.54 and the total to **$0.005911** per 1,000. The
  conclusion (well under a cent per thousand predictions; the pipeline is the largest component)
  holds across the whole range. Linear scaling with rows overstates Glue at scale, because part of
  each run is fixed start-up time.
- **Bridge:** "scored daily" follows this task's production assumption; the case's campaign is
  weekly, which would cut inference volume 7× but leave the 24×7 endpoint cost unchanged. That is
  the point of 2d.

### 2c. Total platform cost (all three systems), per month

| Category | Monthly Cost ($) | Stated Assumption |
|---|---|---|
| Compute (training) | **5.17** | Weekly churn retrain on SageMaker `ml.m5.large` (10.37 hr/run, derived above). The offer and agent systems use a hosted model, so there is no training |
| Compute (inference) | **4,030.22** | Churn endpoint $167.90 (2 × m5.large 24×7). Agent runtime: 8,680 routine contacts/day × 30 = 260,400 sessions × $0.0033 (Lab 3 runtime estimate) = $859.32. Offer runtime: top 10% (210,000) contacted weekly × 4.33 = 910,000 offers × $0.0033 = $3,003.00 |
| Data pipeline, storage and transfer | **687.18** | **All Glue lives here, once**: daily ETL $558.02 + weekly crawl $0.22. Feature Store writes 63M WRU (measured 1 WRU/record) $78.75, reads $15.75 (churn) + $0.29 (offers + agent), online storage 2.15 GB $0.97. S3 ~14.3 GB $0.33. NAT gateway 730 hr $32.85 |
| Third-party APIs and services (Bedrock) | **4,939.81** | Agent: 260,400 sessions × 4,476 input / 282 output tokens (Lab 3 mean of 38 sessions) at $1.10 / $5.50 per M = $1,282.19 + $404.37. Offers (Track B not deployed, assumed 2,000 in / 250 out per offer): 910,000 × … = $2,002.00 + $1,251.25 |
| Human labor (at $80/hr) | **7,413.33** | 92.7 hr/month: ML engineer on-call and retrain ops 40 hr; data engineer 20 hr; ML Lead weekly approval 8.7 hr; QA sampling of agent and offer outputs 20 hr; privacy/compliance 4 hr |
| Platform and tooling | **2.88** | Daily Evidently job 0.25 hr × 30 × $0.05 = $0.38; 4 custom metrics × $0.30; 8 alarms × $0.10; 1 composite alarm $0.50; MLflow **App** $0 |
| **Total** | **17,078.59** | **20.1% of the $85,000/month budget** |

Every row above is the sum of named rows in `docs/lab7-cost-model.csv` (26 rows, sum $17,078.59).

**What the comparison to $85,000 means.** The platform costs a fifth of its budget, and the AWS
infrastructure that Labs 1–6 spent most of their effort on (endpoint, Glue, Feature Store,
monitoring) is **$863/month, 5%** of the total. The money is in people ($7,413, 43%) and LLM calls
plus their runtimes ($8,802, 52%). The decisions that matter are therefore how many offers and
agent sessions run through an LLM, and how much human review each needs, not instance sizes.
The architecture choice made in Lab 3 already avoided one large line: an MLflow **Tracking
Server** at $0.60/hr would add $438/month, more than the churn endpoint and pipeline share combined,
for the same capability the free MLflow App provides.

### 2d. One optimization: daily Batch Transform instead of a 24×7 real-time endpoint

The churn workload is a scheduled batch: the whole customer base is scored once a day (and the
campaign uses it weekly). A real-time endpoint bills every hour whether or not anyone calls it.

| | Arithmetic | Monthly |
|---|---|---|
| Current: real-time endpoint | 2 × `ml.m5.large` × 730 hr × $0.115 | **$167.90** |
| Optimized: daily Batch Transform | 1 × `ml.m5.large` × 3 hr/day × 30 × $0.115. Assumed run time: 2.1M rows × the measured ~4.7 ms p95 = 2.7 hr if scored one row at a time, rounded up for start-up; multi-row batches only make it shorter | **$10.35** |
| Saving | $167.90 − $10.35 | **$157.55/month (93.8%), $1,890.60/year** |

Per 1,000 predictions, inference falls from $0.002665 to $0.000164, and the total from $0.007428
to **$0.004927**.

**Tradeoff, checked against the Lab 6 SLOs.**

| Lab 6 SLO | Survives? | Why |
|---|---|---|
| Availability 99.5% (successful requests) | **No, as written** | There are no requests. It must be replaced by a batch SLO, e.g. "scores published by 05:00 ET on ≥ 99% of days" |
| Latency p95 < 20 ms | **No** | Per-request latency no longer exists. Every score is up to 24 hours old by the time it is used |
| Prediction quality (Recall@10% ≥ 0.25) | Yes | Same model, same scores |
| Fairness (tier gap ≤ 10 pp) | Yes | Same scores |

The operational cost: **the offer system and agent lose on-demand churn scores.** A customer whose
behaviour changes at 9 AM is scored the next morning, and the offer system's 2-second real-time
path reads yesterday's score. The canary rollout also changes from a traffic split to a shadow
batch run compared offline, and drift monitoring reads batch output files instead of endpoint
capture. I would accept this for the weekly retention campaign. I would not accept it if the offer
system has to react within the same session.

---

## 3. Executive Value Scorecard

## NorthStar AI Platform — Q4 2026 Value Scorecard

### Platform Summary
NorthStar loses about 18% of its 2.1 million active customers each year, roughly $128.5M in lost
customer value. The AI platform ranks every customer by how likely they are to stop buying in the
next 90 days, so the retention team can contact the riskiest 10% each week. A customer service
assistant answers routine questions (order status, returns, loyalty points) automatically. The
platform costs about **$17,100 a month to run (20% of the $85,000 budget)**.

### Systems in Production
| System | Business Metric | Current Performance | vs. Target | Status |
|---|---|---|---|---|
| Churn Prediction | Customers who would have left that the campaign actually reaches | Of every 100 customers who will leave, about **33 are on the weekly contact list**; 73 of every 100 people on the list really are at risk | Target: cut annual churn from 18% to 14%. Not reachable with current offers (below) | **Action Required** |
| Customer Service Agent | Routine contacts handled without a person | Passed all 6 test conversations in the October pilot at about **$0.01 per conversation**; not yet live with customers | Not yet measured on real contacts; one known loophole (two small credits can exceed the $50 limit) must be closed first | **Watch** |

### Can We Hit the Stated Target?
**Short answer: no, not with any offer we know how to make, and not by improving the ranking alone.**

1. **What the target needs.** Going from 18% to 14% churn means keeping an extra **84,000
   customers a year** (4% of 2.1 million).
2. **Who we can reach.** About 378,000 customers leave each year (18% of 2.1 million). Our ranking
   puts about 33 of every 100 of them on the contact list, so the campaign reaches about
   **125,400** of them a year. (**Bridge:** this "33 of every 100" was measured on a 10,000-customer
   sample over a 90-day window, and we are assuming it holds for the full base over a year.)
3. **What the offer must achieve.** To keep 84,000 of those 125,400, the offer has to change the
   mind of **67 of every 100 at-risk customers it reaches.**
4. **What offers actually achieve.** Published retention benchmarks put save rates at about **17%**:
   17.4% for e-commerce cancellation offers ([Chargebee](https://go.chargebee.com/rs/463-NSB-124/images/Retention%20for%20eCommerce%20Subscriptions-%20The%20Ultimate%20Cheat%20Sheet.pdf?version=0)),
   16.7% median across 309 apps ([RevenueCat](https://www.revenuecat.com/blog/growth/apple-retention-messaging-benchmarks)).
   Both come from vendors and measure subscription cancellations, so treat them as optimistic for a
   retailer. NorthStar's own generic offer is redeemed by only **6%** today. 67% is about four
   times the best benchmark.
5. **Better ranking does not close it.** Even a perfect ranking cannot put more than about 45 of
   every 100 leavers in the top 10%, because there are more at-risk customers than contact slots.
   At that ceiling the offer would still need to save 49 of every 100, three times the benchmark.
   At a 17% save rate, hitting 84,000 would need 494,000 at-risk customers reached, **more than
   leave in total**. No amount of extra contacting gets there.

**What is achievable.** At a 17% save rate the campaign keeps about **21,300 customers a year**,
lowering churn from **18% to about 17%** and protecting about **$7.2M** of customer value a year
(21,300 × $340), against about **$205,000** a year to run the whole platform. At the 12% redemption
the offer-personalization project is aiming for, it is about 15,000 customers and $5.1M.
**Recommendation to the CDO:** keep the program, and reset the one-year goal to "churn down about 1
point, proven against a holdout group." Pursue the larger gap through the offer itself (what saves
a customer) and through contacting beyond the top 10% where the offer cost is justified. The ranking
is not the bottleneck.

### Attribution
**Method: randomized holdout.** Each week, 10% of the customers on the contact list are chosen at
random and **not** contacted. **Counterfactual:** that group shows what the contacted customers would
have done without the campaign. Impact = 90-day retention of contacted customers minus 90-day
retention of the holdout, times customers contacted, times $340.

**Confidence: Low today, Medium from about March 2027.** Today nothing has been measured: no holdout
has run, and the outcome takes 90 days to observe. After the first 13 weekly groups mature we will
have a measured lift with an error margin. It stays Medium rather than High because holiday
promotions and other campaigns run at the same time and affect both groups only roughly equally.

### Investment Recommendation
| System | Recommendation | Rationale |
|---|---|---|
| Churn Prediction | **Hold** | Running cost is small (about $470 a month for the ranking itself), and a 1-point churn reduction is worth about $7M a year. But a simple "longest time since last purchase" rule already finds 31 of every 100 leavers against the model's 33, so do not expand until the holdout proves the campaign works. Also move daily scoring to a scheduled batch job, which saves about $1,900 a year |
| Customer Service Agent | **Expand (pilot)** | About $0.01 per conversation and 8,680 routine contacts a day. Fix the credit-limit loophole, then run a 4-week trial on real contacts split 50/50 with human agents, measuring satisfaction and repeat contacts |

### Open Questions
- **What share of at-risk customers does an offer actually save?** The whole return on the churn
  program rests on this number, and nobody has measured it. Close it with the holdout above.
- **Do customers handled by the assistant come back with the same problem?** Close it by tracking
  repeat contacts within 7 days in the 50/50 trial.
- **Does the list treat loyalty tiers fairly?** Gold members are found far less often than Bronze
  (15 vs 43 of every 100 leavers). Close it with a tier-balanced contact list in the next model
  version, reviewed by the Chief Privacy Officer.

---

## 4. Value Methodology Note

## Value Methodology Note: Churn Prediction and Weekly Retention Campaign

| Field | Value |
|-------|-------|
| 1. System name | NorthStar churn prediction (registry v10, XGBoost on 11 purchase-behaviour features) feeding the weekly top-decile retention campaign |
| 2. Business objective | Reduce annual customer churn (18% today) by contacting the 10% of active customers most likely to go inactive in the next 90 days with a retention offer, protecting $340 of lifetime value per retained customer |
| 3. Value dimension (efficiency / revenue / risk / experience) | **Revenue**: retained customer lifetime value. Secondary: efficiency, through less discount spend on customers who were not going to leave |
| 4. Primary metric | 90-day retention lift: 90-day retention rate of contacted top-decile customers minus that of the randomized holdout, per weekly cohort |
| 5. Guardrail metrics (>=2) | (a) Offer cost per incrementally retained customer must stay < $340; (b) Recall@10% gap across loyalty tiers ≤ 10 pp (Lab 6 fairness SLO); (c) unsubscribe and complaint rate among contacted customers ≤ 1%; (d) gross margin on redeemed offers not below the generic 20%-discount baseline |
| 6. Attribution method | Randomized holdout: each week 10% of the top decile (about 21,000 customers at production scale) is randomly withheld from all retention offers |
| 7. Counterfactual | Without the model, the retention team ranks on recency alone: it sends the generic 20% discount to the 10% of customers with the longest time since their last purchase (on the lab dataset, everyone ≥ 103 days). Measured on the 10,000-customer dataset, that rule finds **30.8%** of churners with 67.9% of contacts truly at risk, vs the model's **33.2%** and 73.0% on the 3,000-customer holdout: **the rule finds about 93% of the churners the model finds.** So the model's incremental value is the extra ~2.4 points of churners reached (about 8,900 customers a year at production scale), not the whole campaign's effect. The holdout measures campaign vs no campaign; a second arm sent by the recency rule measures model vs rule |
| 8. Measurement window | Rolling weekly cohorts, each read **90 days after its contact date**; results reported as a 13-week (one-quarter) rolling average once the first 13 cohorts have matured |
| 9. Time to observe outcome | **90 days**, the churn label window. A cohort contacted on Monday 2026-12-07 has its outcome on 2027-03-07. The measurement window (field 8) never reports a cohort before its 90 days have elapsed. Until then only leading indicators are reported, labelled as such: offer redemption (about 14 days) and 30-day inactivity among contacted customers (30 days, Lab 6 drift plan). The 30-day **feature** windows (`purchase_frequency_30d`) look back from the scoring date and are not outcome windows |
| 10. Confidence level (Low / Medium / High) | **Low** now: no holdout result exists and no cohort has matured. **Medium** once 13 cohorts have matured (about March 2027): a randomized comparison with an error margin, but seasonal confounders remain (field 11) |
| 11. Known confounders | Holiday promotions (Black Friday to December) lift retention in both arms but not necessarily equally; catalog refreshes and store closures; other marketing campaigns reaching holdout customers; economic shifts; the campaign changing future training labels (treated customers stay *because* they were contacted); loyalty-tier mix differences in small weekly holdouts |
| 12. Financial conversion logic | Annual value = incremental retained customers × $340 − offer cost − platform cost. Incremental retained = (contacted retention − holdout retention) × customers contacted. Example at the 17% benchmark save rate: 21,300 × $340 = $7.25M − platform $205k/yr (Section 2c) − offer cost (to be measured). **Bridge:** $340 is the case's average lifetime value per churned customer; top-decile customers may differ from that average |
| 13. Metric owner and review cadence | **VP of Marketing** owns the primary metric (weekly cohort review once cohorts mature; the campaign is Marketing's). **CFO** reviews the financial conversion quarterly. **Chief Data Officer** reviews the methodology and confidence level quarterly, alongside the Lab 6 model SLOs |

---

## 5. Measurement Reflection

**Weakest assumption 1: offer redemption → 90-day retention.** The pyramid treats a redeemed offer
as a saved customer, but many redeemers would have bought anyway. The entire value case (Section 3)
rests on this link, and no data supports it. **Experiment:** a randomized holdout within the top
decile. Measure 90-day retention, contacted vs not contacted. To detect a 5-point lift (e.g. 60% →
65% retention) at α = 0.05 and 80% power, the two-proportion formula
n = (1.96 + 0.84)² × [0.60 × 0.40 + 0.65 × 0.35] ÷ 0.05² gives **about 1,470 customers per arm**.
With 21,000 holdout customers a week, one weekly cohort is enough, so duration is 1 week of
enrolment + 90 days of follow-up. Success: lift > 0 with the 95% interval excluding 0.

**Weakest assumption 2: alert volume → offer redemption.** The pyramid assumes customers ranked
higher respond to offers at least as well as lower-ranked ones. The highest-risk customers may
already have left mentally and ignore every offer, which would make the top of the list the least
valuable to contact. **Experiment:** within one weekly send, split the contacted top decile into
score bands (top 2%, next 3%, last 5%) and compare 14-day redemption. Detecting 6% vs 9% redemption
needs n ≈ (2.8)² × (0.06 × 0.94 + 0.09 × 0.91) ÷ 0.03² ≈ **1,210 per band**. Every band has more
than 40,000 customers a week at production scale, so 2 weeks is enough. Success: redemption does not
fall as risk rises; if it does, contact the middle bands first.

**Least-observed layer: User Experience.** The platform observes model metrics (CloudWatch, Evidently,
MLflow) and could compute business outcomes from purchase data, but nothing records **what happened
between the score and the outcome**: which customers were actually contacted, with which offer, and
whether they opened or redeemed it. Missing data: campaign send logs and Loyalty Platform redemption
history joined to `customer_id`, score and week. Engineering: (1) the campaign tool writes a send
record (customer, offer variant, score, cohort week, holdout flag) to S3; (2) a Glue job ingests the
Loyalty Platform's redemption history (it already syncs every 4 hours) into a `campaign_outcomes`
table; (3) the weekly evaluation joins both to the 90-day label. Roughly 3–4 weeks of data-engineering
work, after which the first complete record appears 90 days after the first logged send, so the
User Experience → Business Outcome link is first measurable about four months from the start.
