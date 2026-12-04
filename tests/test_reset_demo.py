"""Phase 7.31d (docs/plans/phase-7.31d.md): scripts/reset_demo.py, on a scratch schema of amaze_test and temp folders."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.seed import load_demo_products, load_seed_elements
from tests.conftest import REPO_ROOT, alembic_config, fresh_schema
from tests.configured import a_load, a_registered_feed, approved_element, new_element

_spec = importlib.util.spec_from_file_location("reset_demo", REPO_ROOT / "scripts" / "reset_demo.py")
reset_demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reset_demo)


@pytest.fixture
def used(test_database_url):
    """A migrated scratch schema holding a feed, a load and an extra glossary element, committed."""
    from alembic import command

    with fresh_schema(test_database_url, "reset_check") as (engine, url, _):
        command.upgrade(alembic_config(url), "head")
        with Session(engine) as session:
            feed_id = a_registered_feed(session, "syn_reset")
            approved_element(session, new_element("extra_element"), feed_id=feed_id)
            a_load(session, feed_id)
            session.commit()
        yield engine, url


@pytest.fixture
def folders():
    """Three non-empty roots inside the repository (data/ is git-ignored), one with a read-only file as git leaves."""
    base = REPO_ROOT / "data" / f"reset-test-{uuid.uuid4().hex[:8]}"
    roots = [base / name for name in ("blob", "dropzone", "pipeline-repo")]
    for root in roots:
        (root / "sub").mkdir(parents=True)
        (root / "sub" / "file.txt").write_text("x")
        (root / "top.txt").write_text("x")
    (roots[2] / "sub" / "file.txt").chmod(0o444)
    yield roots
    reset_demo.empty(base)  # the read-only file would make a plain rmtree leave the folder behind
    base.rmdir()


def feeds(engine) -> int:
    with engine.connect() as connection:
        return connection.execute(text("SELECT count(*) FROM feeds")).scalar_one()


def arm(monkeypatch, url, roots, *, a_test_database_is_fine=False):
    monkeypatch.setenv("DEMO_RESET", "yes")
    monkeypatch.setattr(reset_demo, "target", lambda: (url, list(roots)))
    if a_test_database_is_fine:  # amaze_test is refused by the real check (assumption 4)
        monkeypatch.setattr(reset_demo, "is_test_database", lambda name: False)


def untouched(engine, roots) -> bool:
    return feeds(engine) == 1 and all((r / "top.txt").exists() for r in roots)


@pytest.mark.parametrize("env, argv", [(None, ["--yes"]), ("no", ["--yes"]), ("yes", [])])
def test_refused_without_demo_reset_and_yes(used, folders, monkeypatch, capsys, env, argv):
    engine, url = used
    arm(monkeypatch, url, folders, a_test_database_is_fine=True)
    monkeypatch.delenv("DEMO_RESET") if env is None else monkeypatch.setenv("DEMO_RESET", env)
    assert reset_demo.main(argv) == 1
    assert "REFUSED" in capsys.readouterr().err and untouched(engine, folders)


def test_a_test_database_name_is_refused_before_anything_is_dropped(used, folders, monkeypatch, capsys):
    engine, url = used
    arm(monkeypatch, url, folders)
    assert reset_demo.main(["--yes"]) == 1
    assert "amaze_test" in capsys.readouterr().err and untouched(engine, folders)
    assert reset_demo.is_test_database("amaze_test") and reset_demo.is_test_database("other_test")
    assert not reset_demo.is_test_database("amaze")


@pytest.mark.parametrize("bad", [REPO_ROOT.parent / "elsewhere", REPO_ROOT, REPO_ROOT / "data" / ".." / "..",
                                 REPO_ROOT / ".git"])
def test_a_root_outside_the_repository_is_refused_before_anything_is_dropped(used, folders, monkeypatch, capsys, bad):
    engine, url = used
    arm(monkeypatch, url, [folders[0], Path(bad)], a_test_database_is_fine=True)
    assert reset_demo.main(["--yes"]) == 1
    assert "REFUSED" in capsys.readouterr().err and untouched(engine, folders)


def test_dropzone_root_at_the_core_folder_is_refused_and_nothing_is_dropped(used, monkeypatch, capsys):
    engine, url = used
    emptied: list[Path] = []
    monkeypatch.setattr(reset_demo, "empty", emptied.append)  # never really empty core/, even if the check fails
    monkeypatch.setenv("DROPZONE_ROOT", str(REPO_ROOT / "core"))
    # the other two are good ones (conftest points the pipeline root outside the repository, which is refused by itself)
    monkeypatch.setenv("LOCAL_BLOB_ROOT", str(REPO_ROOT / "data" / "blob"))
    monkeypatch.setenv("PIPELINE_REPO_ROOT", str(REPO_ROOT / "data" / "pipeline-repo"))
    roots = reset_demo.target()[1]  # the roots as the script reads them; the database is the scratch schema
    assert REPO_ROOT / "core" in roots
    arm(monkeypatch, url, roots, a_test_database_is_fine=True)
    assert reset_demo.main(["--yes"]) == 1
    assert "REFUSED" in capsys.readouterr().err and feeds(engine) == 1 and emptied == []


def test_the_data_folder_itself_is_allowed():
    reset_demo.check_root(REPO_ROOT / "data")


def test_a_reset_leaves_the_seed_glossary_the_demo_products_and_empty_folders(used, folders, monkeypatch, capsys):
    engine, url = used
    arm(monkeypatch, url, folders, a_test_database_is_fine=True)
    assert reset_demo.main(["--yes"]) == 0
    engine.dispose()
    seeded = len(load_seed_elements())
    with engine.connect() as connection:
        keys = set(connection.execute(text("SELECT key FROM glossary_elements")).scalars())
        for table in ("feeds", "proposals", "rules", "loads", "notifications", "sla_configs", "defects", "saved_queries"):
            assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
        codes = set(connection.execute(text("SELECT code FROM products")).scalars())
        head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert keys == {e["key"] for e in load_seed_elements()}
    assert codes == {p["code"] for p in load_demo_products()}
    assert all(root.is_dir() and not list(root.iterdir()) for root in folders)
    out = capsys.readouterr().out
    assert "amaze_test" in out and all(str(r) in out for r in folders)
    assert out.rstrip().splitlines()[-3:] == [f"Alembic head: {head}", f"Glossary elements: {seeded}", "Reset done"]
