"""
Lab 7 Task 2 - NorthStar unit economics and platform cost model.

Every dollar is usage x published rate. Rates come from docs/lab7-rate-card.txt
(Price List API, pulled 2026-12-01) except Bedrock tokens (Bedrock pricing page,
read 2026-12-01; the Price List API has no output-token prices). Measured usage
comes from docs/lab6-usage-log.txt, docs/lab7-cost-explorer.txt and
docs/lab3-evidence/agent-cost.csv. Everything else is a stated assumption.

    python scripts/lab7_cost_model.py      # writes docs/lab7-cost-model.csv, prints the arithmetic
"""

import csv

# ── Rate card (USD) ─────────────────────────────────────────────────────────
RATE = {
    "host_m5_large_hr": 0.115,        # USE1-Host:ml.m5.large
    "host_t2_medium_hr": 0.056,       # USE1-Host:ml.t2.medium
    "tsform_m5_large_hr": 0.115,      # USE1-Tsform:ml.m5.large
    "train_m5_large_hr": 0.115,       # USE1-Train:ml.m5.large
    "proc_t3_medium_hr": 0.05,        # USE1-Processing:ml.t3.medium
    "fs_read_ru": 0.25 / 1e6,         # USE1-FeatureStore:ReadRequestUnits
    "fs_write_ru": 1.25 / 1e6,        # USE1-FeatureStore:WriteRequestUnits
    "fs_storage_gb_mo": 0.45,         # USE1-FeatureStore:TimedAndPITRStorage
    "glue_etl_dpu_hr": 0.44,          # USE1-ETL-DPU-Hour (Glue 4.0)
    "glue_crawler_dpu_hr": 0.44,      # USE1-Crawler-DPU-Hour
    "cw_metric_mo": 0.30,             # CW:MetricMonitorUsage, first-10,000 tier (NOT the $0.02 tier)
    "cw_alarm_mo": 0.10,              # CW:AlarmMonitorUsage
    "cw_composite_alarm_mo": 0.50,    # CW:CompositeAlarmMonitorUsage
    "s3_gb_mo": 0.023,                # TimedStorage-ByteHrs, first 50 TB
    "nat_hr": 0.045,                  # NatGateway-Hours
    "haiku45_in_tok": 1.10 / 1e6,     # Bedrock page, Claude 4.5 Haiku, geo cross-region (us.*)
    "haiku45_out_tok": 5.50 / 1e6,
    "agent_runtime_session": 0.0033,  # Lab 3 AgentCore runtime estimate per session (agent/harness_client.py)
    "labor_hr": 80.0,                 # handout
}

# ── Case figures (business math) ────────────────────────────────────────────
CUSTOMERS = 2_100_000
DAYS = 30                       # 30-day month
HOURS = 730                     # AWS monthly-hours convention
WEEKS = 52 / 12                 # 4.333 weeks per month
REVENUE = 3.2e9
AOV_STORE, AOV_ONLINE, ONLINE_SHARE = 87, 112, 0.28
CONTACTS_PER_DAY, ROUTINE_SHARE = 14_000, 0.62

# ── Measured (lab) ──────────────────────────────────────────────────────────
LAB_TXNS = 163_255              # northstar-raw-sample.csv rows
LAB_WINDOW_DAYS = 455           # 2025-04-01 .. 2026-06-30
LAB_CUSTOMERS = 10_000          # training customers (9,999 after Lab 2 dedup)
GLUE_DPU_S = {"2026-11-16 (Cost Explorer 0.1578 DPU-hr)": 568, "2026-12-01 (job runs 211+367)": 578}
GLUE_DPU_S_HANDOUT_LOW = 380    # handout's reference range 380-502
CRAWLER_DPU_HR = 0.1128         # Cost Explorer, Nov 2026, one crawl
TRAIN_HR_LAB = 0.0494           # Cost Explorer USE1-TrSpt:ml.m5.large, one Lab 4 CI training job
AGENT_IN_TOK, AGENT_OUT_TOK = 4476.29, 282.34   # mean of 38 Lab 3 sessions
RAW_BYTES_PER_TXN = 13_582_469 / LAB_TXNS

# ── Derived scale ───────────────────────────────────────────────────────────
predictions_mo = CUSTOMERS * DAYS                                  # scored daily
txns_yr = REVENUE * (1 - ONLINE_SHARE) / AOV_STORE + REVENUE * ONLINE_SHARE / AOV_ONLINE
txns_per_pass = txns_yr * LAB_WINDOW_DAYS / 365                    # same look-back window as the lab
scale = txns_per_pass / LAB_TXNS
glue_dpu_hr_lab = max(GLUE_DPU_S.values()) / 3600
glue_dpu_hr_prod = glue_dpu_hr_lab * scale
train_hr_prod = TRAIN_HR_LAB * CUSTOMERS / LAB_CUSTOMERS
agent_sessions_mo = CONTACTS_PER_DAY * ROUTINE_SHARE * DAYS
offers_mo = CUSTOMERS * 0.10 * WEEKS                               # top decile contacted weekly
OFFER_IN_TOK, OFFER_OUT_TOK = 2000, 250                            # assumption (RAG prompt + offer text)
PIPELINE_CONSUMERS = 2                                             # churn + offer generation read the feature table

rows = []


def add(item, cat, qty, unit, rate, source, assumption):
    rows.append({"line_item": item, "category": cat, "usage_quantity": round(qty, 4), "unit": unit,
                 "rate_usd": rate, "monthly_cost_usd": round(qty * rate, 2),
                 "source": source, "assumption": assumption})


C1, C2, C3, C4, C5, C6 = ("1 Compute (training)", "2 Compute (inference)",
                          "3 Data pipeline, storage and transfer", "4 Third-party APIs (Bedrock)",
                          "5 Human labor", "6 Platform and tooling")
RC = "Price List API 2026-12-01"

# 1 Training
add("Churn retraining, SageMaker ml.m5.large", C1, train_hr_prod * WEEKS, "hr", RATE["train_m5_large_hr"], RC,
    f"weekly retrain; lab CI job {TRAIN_HR_LAB} hr on 10k customers scaled x{CUSTOMERS // LAB_CUSTOMERS} to 2.1M; today it runs on a laptop ($0 on AWS)")
# 2 Inference
add("Churn real-time endpoint 2 x ml.m5.large 24x7", C2, 2 * HOURS, "hr", RATE["host_m5_large_hr"], RC,
    "as architected in Labs 5-6: champion + canary, non-burstable so it can auto-scale")
add("Offer generation runtime", C2, offers_mo, "session", RATE["agent_runtime_session"], "Lab 3 runtime estimate",
    "top 10% (210,000) contacted weekly; one runtime session per offer, same per-session cost as the Lab 3 agent")
add("Customer service agent runtime", C2, agent_sessions_mo, "session", RATE["agent_runtime_session"], "Lab 3 runtime estimate",
    "14,000 contacts/day x 62% routine handled by the agent x 30 days")
# 3 Pipeline, storage, transfer
add("Glue ETL transform + feature engineer", C3, glue_dpu_hr_prod * DAYS, "DPU-hr", RATE["glue_etl_dpu_hr"], RC,
    f"daily pass; measured {max(GLUE_DPU_S.values())} DPU-s per lab pass x scale {scale:.0f} (case transactions over the same 455-day window / 163,255 lab rows); linear scaling")
add("Glue crawler", C3, CRAWLER_DPU_HR * WEEKS, "DPU-hr", RATE["glue_crawler_dpu_hr"], RC,
    "weekly schema crawl; measured 0.1128 DPU-hr per crawl; crawl cost follows files/partitions, not rows, so unscaled")
add("Feature Store writes", C3, CUSTOMERS * DAYS, "WRU", RATE["fs_write_ru"], RC,
    "daily refresh of 2.1M records; measured 1 WRU per record (9,999 WRU for 9,999 records, Cost Explorer)")
add("Feature Store online reads (churn)", C3, predictions_mo, "RRU", RATE["fs_read_ru"], RC,
    "one read per churn prediction, 2.1M/day")
add("Feature Store online reads (offers + agent)", C3, offers_mo + agent_sessions_mo, "RRU", RATE["fs_read_ru"], RC,
    "one customer-profile read per offer and per agent session")
add("Feature Store online storage", C3, CUSTOMERS * 1024 / 1e9, "GB-mo", RATE["fs_storage_gb_mo"], RC,
    "2.1M records x ~1 KB")
add("S3 storage (raw, processed, features, capture)", C3, 4 * txns_per_pass * RAW_BYTES_PER_TXN / 1e9, "GB-mo",
    RATE["s3_gb_mo"], RC, f"raw window {txns_per_pass / 1e6:.1f}M txns x {RAW_BYTES_PER_TXN:.0f} B, x4 for processed/features/capture copies")
add("NAT gateway (Glue VPC egress)", C3, HOURS, "hr", RATE["nat_hr"], RC, "one NAT gateway 24x7, as built in Lab 2")
# 4 Bedrock
add("Agent input tokens, Claude Haiku 4.5", C4, agent_sessions_mo * AGENT_IN_TOK, "token", RATE["haiku45_in_tok"],
    "Bedrock pricing page 2026-12-01", "mean 4,476 input tokens/session measured over 38 Lab 3 sessions")
add("Agent output tokens, Claude Haiku 4.5", C4, agent_sessions_mo * AGENT_OUT_TOK, "token", RATE["haiku45_out_tok"],
    "Bedrock pricing page 2026-12-01", "mean 282 output tokens/session measured over 38 Lab 3 sessions")
add("Offer generation input tokens, Claude Haiku 4.5", C4, offers_mo * OFFER_IN_TOK, "token", RATE["haiku45_in_tok"],
    "Bedrock pricing page 2026-12-01", "assumed 2,000 input tokens per offer (customer profile + retrieved offer rules); Track B not deployed")
add("Offer generation output tokens, Claude Haiku 4.5", C4, offers_mo * OFFER_OUT_TOK, "token", RATE["haiku45_out_tok"],
    "Bedrock pricing page 2026-12-01", "assumed 250 output tokens per offer")
# 5 Labor
for item, hrs, why in [
        ("ML engineer: on-call, monitoring, retrain ops", 40, "10 h/week; runbook triage and weekly retrain"),
        ("Data engineer: pipeline operations", 20, "5 h/week; Glue failures, schema changes"),
        ("ML Lead: model approval and weekly review", 2 * WEEKS, "2 h per weekly approval"),
        ("QA review of sampled agent and offer outputs", 20, "5 h/week of transcript and offer sampling"),
        ("Privacy/compliance review", 4, "monthly fairness SLO and erasure requests")]:
    add(item, C5, hrs, "hr", RATE["labor_hr"], "handout $80/hr", why)
# 6 Platform and tooling
add("Evidently drift job, ml.t3.medium", C6, 0.25 * DAYS, "hr", RATE["proc_t3_medium_hr"], RC,
    "daily run; measured 139 s on 709 rows, assumed 15 min on a full day of capture")
add("CloudWatch custom metrics", C6, 4, "metric-mo", RATE["cw_metric_mo"], RC, "the 4 NorthStar/ChurnModel metrics from Lab 6")
add("CloudWatch alarms", C6, 8, "alarm-mo", RATE["cw_alarm_mo"], RC, "the 8 Lab 6 metric alarms")
add("CloudWatch composite alarm", C6, 1, "alarm-mo", RATE["cw_composite_alarm_mo"], RC, "Lab 6 suppression rule S1")
add("MLflow App (serverless)", C6, 1, "app-mo", 0.0, "AWS: no additional charge",
    "kept instead of an MLflow Tracking Server at $0.60/hr ($438/mo)")

# ── Write CSV ───────────────────────────────────────────────────────────────
with open("docs/lab7-cost-model.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)

total = round(sum(r["monthly_cost_usd"] for r in rows), 2)
by_cat = {}
for r in rows:
    by_cat[r["category"]] = round(by_cat.get(r["category"], 0) + r["monthly_cost_usd"], 2)


def cost(name):
    return next(r["monthly_cost_usd"] for r in rows if r["line_item"] == name)


# ── 2b cost per 1,000 churn predictions ─────────────────────────────────────
k = predictions_mo / 1000
inf = cost("Churn real-time endpoint 2 x ml.m5.large 24x7")
trn = cost("Churn retraining, SageMaker ml.m5.large")
fsr = cost("Feature Store online reads (churn)")
pipe = (cost("Glue ETL transform + feature engineer") + cost("Glue crawler")) / PIPELINE_CONSUMERS
per_k = (inf + trn + fsr + pipe) / k
pipe_low = (glue_dpu_hr_prod * GLUE_DPU_S_HANDOUT_LOW / max(GLUE_DPU_S.values()) * DAYS * RATE["glue_etl_dpu_hr"]
            + cost("Glue crawler")) / PIPELINE_CONSUMERS

# ── 2d optimization: daily Batch Transform instead of a 24x7 endpoint ───────
BATCH_HR_PER_DAY = 3.0          # assumption: 2.1M rows x ~4.7 ms (measured p95) = 2.7 h one row at a time, rounded up; batching only makes it faster
batch = BATCH_HR_PER_DAY * DAYS * RATE["tsform_m5_large_hr"]

if __name__ == "__main__":
    print(f"predictions/month       {predictions_mo:,.0f}  ({k:,.0f} thousands)")
    print(f"transactions/year       {txns_yr:,.0f};  per 455-day pass {txns_per_pass:,.0f};  scale x{scale:.1f}")
    print(f"Glue per prod pass      {glue_dpu_hr_lab:.4f} DPU-hr x {scale:.1f} = {glue_dpu_hr_prod:.2f} DPU-hr")
    print(f"training per run        {train_hr_prod:.2f} hr = ${train_hr_prod * RATE['train_m5_large_hr']:.2f}")
    print(f"agent sessions/month    {agent_sessions_mo:,.0f};  offers/month {offers_mo:,.0f}")
    print("\n2b per 1,000 churn predictions")
    for n, v in [("inference", inf), ("training", trn), ("FS reads", fsr), ("pipeline (1/2)", pipe)]:
        print(f"  {n:16} ${v:10.2f}/mo / {k:,.0f} = ${v / k:.6f}")
    print(f"  TOTAL                                 = ${per_k:.6f}  -> ${per_k:.3f} per 1,000")
    print(f"  pipeline at handout low 380 DPU-s: ${pipe_low:.2f}/mo -> total ${(inf + trn + fsr + pipe_low) / k:.6f}")
    print("\n2c by category")
    for c, v in by_cat.items():
        print(f"  {c:40} ${v:12,.2f}")
    print(f"  {'TOTAL':40} ${total:12,.2f}   = {total / 85000:.1%} of $85,000")
    print(f"\n2d endpoint ${inf:.2f}/mo -> batch ${batch:.2f}/mo, saving ${inf - batch:.2f} ({(inf - batch) / inf:.1%}),"
          f" ${12 * (inf - batch):,.2f}/yr; per-1k inference ${inf / k:.6f} -> ${batch / k:.6f}")
