"""0.1.3: undo/redo of insert()/delete(), to_json/to_csv, join(how="left"), CLI diff/apply."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import reflet as rf


def _view(path: Path) -> rf.View:  # type: ignore[name-defined]
    return rf.Source(str(path), key="id").run()


def test_undo_redo_insert(clients_csv: Path) -> None:
    view = _view(clients_csv)
    view.insert(id=9, name="New", country="FR", price=1)
    assert len(view) == 5 and len(view.diff()) == 4
    assert view.undo() is True
    assert len(view) == 4 and view.diff() == []
    assert view.redo() is True
    assert len(view) == 5
    view.sync()
    assert "New" in clients_csv.read_text()


def test_undo_delete_then_sync_is_noop(clients_csv: Path) -> None:
    before = clients_csv.read_text()
    view = _view(clients_csv)
    view.delete(0)
    assert len(view) == 3
    view.undo()
    assert len(view) == 4
    assert view.sync() == []
    assert clients_csv.read_text() == before


@pytest.mark.parametrize("policy", ["ignore", "delete"])
def test_undo_delete_policies(clients_csv: Path, policy: str) -> None:
    view = _view(clients_csv)
    view.delete(1, on_delete=policy)
    assert view.undo() and view.redo()
    assert len(view) == 3
    view.sync()
    expected = 3 if policy == "delete" else 4
    assert clients_csv.read_text().count("\n") == expected + 1


def test_undo_interleaves_edit_insert_and_synced_insert(clients_csv: Path) -> None:
    view = _view(clients_csv)
    view[0].name = "Changed"
    view.insert(id=9, name="New", country="FR", price=1)
    view.sync()
    assert view.undo()  # the sync
    assert "New" not in clients_csv.read_text()
    assert view.undo()  # the insert
    assert len(view) == 4
    assert view.undo()  # the edit
    assert str(view[0].name) == "Martin"
    # re-insert + sync after an undone sync must not duplicate the row
    view.insert(id=9, name="New", country="FR", price=1)
    view.sync()
    assert clients_csv.read_text().count("New") == 1


def test_to_json_and_csv(clients_csv: Path, tmp_path: Path) -> None:
    view = _view(clients_csv)
    view[0].name = "Zoë"
    out_json, out_csv = tmp_path / "o.json", tmp_path / "o.csv"
    text = view.to_json(str(out_json), fields=["id", "name"])
    assert json.loads(out_json.read_text(encoding="utf-8"))[0] == {"id": 1, "name": "Zoë"}
    assert "Zoë" in text
    csv_text = view.to_csv(str(out_csv), fields=["id", "name"])
    assert csv_text.splitlines()[:2] == ["id,name", "1,Zoë"]
    assert out_csv.read_text(encoding="utf-8") == csv_text
    assert "Zoë" not in clients_csv.read_text()  # exports never touch the source


def test_to_csv_empty_view_and_none(clients_csv: Path) -> None:
    empty = rf.Source(str(clients_csv)).filter(lambda r: False).run()
    assert empty.to_csv() == "" and empty.to_json() == "[]"


def test_join_left_keeps_unmatched(clients_csv: Path, tmp_path: Path) -> None:
    orders = tmp_path / "orders.csv"
    orders.write_text("order_id,client_id,amount\n100,1,50\n101,3,75\n")
    view = (
        rf.Source(str(clients_csv), key="id")
        .join(rf.Source(str(orders)), on="id", other_on="client_id", prefix="o_", how="left")
        .run()
    )
    assert len(view) == 4
    rows = {int(str(r.id)): r for r in view}
    assert int(str(rows[1].o_amount)) == 50
    assert rows[2].o_amount.value is None
    with pytest.raises(rf.ReadOnlyFieldError):
        rows[2].o_amount = 5
    rows[2].name = "Edited"
    view.sync()
    assert "Edited" in clients_csv.read_text()


def test_join_rejects_unknown_how(clients_csv: Path) -> None:
    with pytest.raises(ValueError, match="how"):
        rf.Source(str(clients_csv)).join(rf.Source(str(clients_csv)), on="id", how="outer")


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "reflet", *args], capture_output=True, text=True, check=True
    )


def test_cli_diff_and_apply(tmp_path: Path, clients_csv: Path) -> None:
    script = tmp_path / "p.py"
    script.write_text(
        "import reflet as rf\n"
        f"pipeline = rf.Source({str(clients_csv)!r}, key='id')\n"
        "def edit(view):\n    view[0].name = 'Zed'\n"
    )
    before = clients_csv.read_text()
    out = _cli("diff", str(script)).stdout
    assert "Martin" in out and "Zed" in out and "would write 1" in out
    assert _cli("apply", "--dry-run", str(script)).stdout == out
    assert clients_csv.read_text() == before
    assert "wrote 1 change(s)" in _cli("apply", str(script)).stdout
    assert "Zed" in clients_csv.read_text()


def test_cli_diff_without_edit_hook(tmp_path: Path, clients_csv: Path) -> None:
    script = tmp_path / "p.py"
    script.write_text(f"import reflet as rf\npipeline = rf.Source({str(clients_csv)!r})\n")
    assert _cli("diff", str(script)).stdout.strip() == "(no changes)"


# --- security hardening -------------------------------------------------------


def test_sync_preserves_file_mode_and_symlink(clients_csv: Path, tmp_path: Path) -> None:
    import os
    import stat

    clients_csv.chmod(0o644)
    link = tmp_path / "link.csv"
    link.symlink_to(clients_csv)
    view = rf.Source(str(link), key="id").run()
    view[0].name = "Via link"
    view.sync()
    assert link.is_symlink()
    assert "Via link" in clients_csv.read_text()
    assert stat.S_IMODE(os.stat(clients_csv).st_mode) == 0o644


def test_sqlite_missing_file_is_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "nope.db"
    with pytest.raises(ValueError, match="can't open"):
        rf.Source(str(missing), table="t").run()
    assert not missing.exists()


def test_to_csv_escape_formulas(clients_csv: Path) -> None:
    view = _view(clients_csv)
    view[0].name = "=HYPERLINK(1)"
    view[1].price = -5
    assert "\n1,=HYPERLINK" in "\n" + view.to_csv()
    escaped = view.to_csv(escape_formulas=True)
    assert "'=HYPERLINK(1)" in escaped and ",-5" in escaped


def test_declarative_csv_delimiter(tmp_path: Path) -> None:
    from reflet.declarative import pipeline_from_dict

    path = tmp_path / "semi.csv"
    path.write_text("id;name\n1;A\n")
    view = pipeline_from_dict({"source": {"path": str(path), "delimiter": ";"}}).run()
    assert view.to_dicts() == [{"id": 1, "name": "A"}]
