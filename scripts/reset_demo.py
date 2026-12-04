"""Reset the demo to a fresh start (phase 7.31d). Run with the app stopped:

    scripts\\reset_demo.ps1 --yes      (Windows, with $env:DEMO_RESET = "yes")
    DEMO_RESET=yes bash scripts/reset_demo.sh --yes      (Replit)

Drops and rebuilds the app's schema of DATABASE_URL (alembic upgrade head, the glossary seed, the demo products) and
empties LOCAL_BLOB_ROOT, DROPZONE_ROOT and PIPELINE_REPO_ROOT. Every check runs before anything is dropped.
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))  # run as a file: the project's packages are found from the repository

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402


class Refused(RuntimeError):
    """The reset does not run; nothing was changed."""


def target() -> tuple[str, list[Path]]:
    """(DATABASE_URL, the three roots), as the app reads them."""
    from ports.config import load_settings
    from ports.db import get_database_url

    settings = load_settings()
    roots = [settings.local_blob_root, settings.dropzone_root, settings.pipeline_repo_root]
    return get_database_url(), [r if r.is_absolute() else REPO_ROOT / r for r in roots]


def is_test_database(name: str | None) -> bool:
    return not name or name == "amaze_test" or name.endswith("_test")


def check_root(root: Path) -> None:
    found = root.resolve()
    if REPO_ROOT not in found.parents or ".git" in found.relative_to(REPO_ROOT).parts:
        raise Refused(f"{found} is not a folder inside the repository {REPO_ROOT}")


def _writable_then_retry(func, path, _error) -> None:  # git's object files are read-only on Windows
    os.chmod(path, stat.S_IWRITE)
    func(path)


def empty(root: Path) -> None:
    """Remove what is in the folder; the folder stays. A link is removed, never followed."""
    root.mkdir(parents=True, exist_ok=True)
    for child in root.iterdir():
        if child.is_junction():
            child.rmdir()
        elif child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, onexc=_writable_then_retry)
        else:
            if not child.is_symlink():
                child.chmod(stat.S_IWRITE | stat.S_IREAD)
            child.unlink()


def rebuild_schema(url: str) -> tuple[str, int]:
    """Drop, create, migrate, seed. Returns (Alembic head, glossary elements)."""
    from core.repositories.glossary import GlossaryRepository
    from core.seed import seed_demo, seed_glossary

    engine = create_engine(url)
    try:
        with engine.begin() as connection:  # one transaction: a refused drop leaves the schema as it was
            schema = connection.execute(text("SELECT current_schema()")).scalar_one()
            if schema is None:
                raise Refused("DATABASE_URL has no current schema")
            quoted = engine.dialect.identifier_preparer.quote(schema)
            connection.execute(text("SET LOCAL lock_timeout = '10s'"))
            connection.execute(text(f"DROP SCHEMA {quoted} CASCADE"))
            connection.execute(text(f"CREATE SCHEMA {quoted}"))
        engine.dispose()
        config = Config(str(REPO_ROOT / "alembic.ini"), attributes={"configure_logger": False})
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        command.upgrade(config, "head")
        with Session(engine) as session:
            seed_glossary(session)
            seed_demo(session)
            session.commit()
            elements = len(GlossaryRepository(session).list_current())
            head = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        return head, elements
    except OperationalError as exc:
        raise Refused(f"The database did not answer or is in use. Stop the app first. ({exc.orig})") from None
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reset_demo", description="Reset the demo to a fresh start.")
    parser.add_argument("--yes", action="store_true", help="confirm that everything is deleted")
    args = parser.parse_args(argv)
    try:
        if os.environ.get("DEMO_RESET") != "yes" or not args.yes:
            raise Refused("Set DEMO_RESET=yes in the environment and pass --yes")
        url, roots = target()
        name = make_url(url).database
        if is_test_database(name):
            raise Refused(f"Database {name!r} is a test database (amaze_test, or a name ending in _test)")
        for root in roots:
            check_root(root)
        print(f"Database to reset: {name}")
        for root in roots:
            print(f"Folder to empty:   {root}", flush=True)
        head, elements = rebuild_schema(url)
        for root in roots:
            empty(root)
    except Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1
    print(f"Alembic head: {head}")
    print(f"Glossary elements: {elements}")
    print("Reset done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
