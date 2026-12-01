"""
NorthStar - send distinct, one-row-per-request traffic to the churn endpoint.

Lab 6 Task 1. The drift job needs >= 500 DISTINCT captured rows in the
champion window: evidently_drift.load_capture drops byte-identical payloads
(trap 13), and a multi-row request is captured as one string (one row).

    python monitoring/send_traffic.py --features-dir data/features --n 800

Rows are sampled from the Lab 2 feature set, so the expected drift result is
"no drift" -- that is a pass; fabricated drift is not.
"""

import argparse
import collections
import glob
import sys

import boto3
import pandas as pd

sys.path.insert(0, "models/churn")
import churn_model  # noqa: E402  (FEATURE_COLUMNS, the endpoint's payload order)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--features-dir", default="data/features")
    ap.add_argument("--n", type=int, default=800)
    ap.add_argument("--endpoint", default="northstar-churn-prod")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--region", default="us-east-1")
    args = ap.parse_args()

    files = glob.glob(f"{args.features_dir}/**/*.parquet", recursive=True)
    if not files:
        raise SystemExit(f"no parquet under {args.features_dir}")
    df = pd.concat(pd.read_parquet(p) for p in files)
    rows = (df[churn_model.FEATURE_COLUMNS].astype(float)
            .drop_duplicates().sample(min(args.n, len(df)), random_state=args.seed))

    rt = boto3.client("sagemaker-runtime", region_name=args.region)
    counts = collections.Counter()
    for i, r in enumerate(rows.itertuples(index=False), 1):
        resp = rt.invoke_endpoint(EndpointName=args.endpoint, ContentType="text/csv",
                                  Body=",".join(repr(x) for x in r))
        counts[resp["InvokedProductionVariant"]] += 1
        if i % 100 == 0:
            print(f"{i} sent  {dict(counts)}", flush=True)
    print(f"done: {sum(counts.values())} one-row requests  {dict(counts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
