"""Full refresh: download -> stage (XML -> parquet) -> dbt build -> geocode new stores
-> rebuild what depends on coordinates -> export web data -> report.
Chains listed in KAMTSAN_KAGGLE_CHAINS are staged from the Kaggle dump instead of scraped.

    python -m kamtsan.pipeline
    python -m kamtsan.pipeline --skip-download          # re-parse/rebuild from raw on disk
    python -m kamtsan.pipeline --chains SHUFERSAL --limit 5
"""
import argparse
import datetime as dt
import os
import subprocess
import sys

from . import download, stage
from .config import CHAINS, KAGGLE_CHAINS, ROOT


def run_dbt(*args: str) -> None:
    dbt = os.path.join(os.path.dirname(sys.executable), "dbt")
    subprocess.run([dbt, "build", "--profiles-dir", ".", *args], cwd=ROOT / "dbt", check=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chains", nargs="+", default=CHAINS)
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--limit", type=int, default=None, help="max PriceFull files per chain")
    ap.add_argument("--skip-download", action="store_true")
    ap.add_argument("--force-stage", action="store_true")
    ap.add_argument("--skip-geocode", action="store_true")
    args = ap.parse_args()

    from_kaggle = [c for c in args.chains if c in KAGGLE_CHAINS]
    scraped = [c for c in args.chains if c not in from_kaggle]
    if not args.skip_download and scraped:
        sys.argv = [sys.argv[0], "--date", args.date, "--chains", *scraped] + (
            ["--limit", str(args.limit)] if args.limit else [])
        download.main()
    stage.stage(args.date, scraped, args.force_stage, max(1, (os.cpu_count() or 2) - 1))
    if from_kaggle:
        from . import kaggle_source
        for c in from_kaggle:                # a stale or missing dump skips the chain for the day;
            kaggle_source.stage(c, args.date, force=args.force_stage)   # history keeps its rows open
    run_dbt()
    if not args.skip_geocode:
        from . import geocode
        sys.argv = [sys.argv[0]]
        geocode.main()                       # only new / changed stores hit Nominatim
        run_dbt("--select", "store_geo+")    # stores + web models pick up coordinates
    from . import export_web, report
    export_web.main()
    sys.argv = [sys.argv[0]]
    report.main()


if __name__ == "__main__":
    main()
