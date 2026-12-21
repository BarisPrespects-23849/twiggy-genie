"""Seed the catalogue: `uv run python -m app.seed [--force] [--dataset PATH]`."""

import argparse
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.db import create_db_engine
from app.seed.catalogue import DatasetError, seed_catalogue


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Seed the Twiggy catalogue from the official dataset.")
    parser.add_argument("--dataset", type=Path, default=settings.dataset_dir)
    parser.add_argument("--force", action="store_true", help="re-apply even if the checksum is unchanged")
    args = parser.parse_args()

    engine = create_db_engine(settings.migration_url)
    try:
        report = seed_catalogue(engine, args.dataset, force=args.force)
    except DatasetError as exc:
        print(f"Seed aborted: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    if report.skipped:
        print(
            f"Catalogue already up to date (dataset {report.dataset_sha256[:12]}). Use --force to re-apply."
        )
    else:
        print(
            f"Seeded {report.restaurants} restaurants and {report.dishes} dishes "
            f"(inserted {report.rows_inserted}, updated {report.rows_updated}, "
            f"descriptions flagged {report.descriptions_flagged})."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
