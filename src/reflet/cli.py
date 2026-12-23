"""Command-line interface: `python -m reflet show|why|fields|diff|apply ...`."""

from __future__ import annotations

import argparse
import json
import runpy
import sys
from collections.abc import Callable

from reflet import __version__
from reflet._render import render_table
from reflet.declarative import pipeline_from_json
from reflet.errors import RefletError
from reflet.pipeline import Pipeline
from reflet.view import Change, View


def _load(script: str) -> tuple[Pipeline, Callable[[View], object] | None]:
    """Load `pipeline` (and, for .py scripts, the optional `edit(view)` hook)."""
    if script.endswith(".json"):
        return pipeline_from_json(script), None
    namespace    = runpy.run_path(script)
    pipeline     = namespace.get("pipeline")
    if pipeline is None or not isinstance(pipeline, Pipeline):
        raise SystemExit(f"{script}: no module-level `pipeline = rf.Source(...)...` found")
    edit = namespace.get("edit")
    return pipeline, (edit if callable(edit) else None)


def _run(script: str) -> View:
    return _load(script)[0].run()


def _edited_view(script: str) -> View:
    pipeline, edit = _load(script)
    view = pipeline.run()
    if edit is not None:
        edit(view)
    return view


def _print_changes(changes: list[Change], *, dry_run: bool) -> None:
    if not changes:
        print("(no changes)")
        return
    for change in changes:
        print(change)
    verb = "would write" if dry_run else "wrote"
    print(f"{verb} {len(changes)} change(s)")


def cmd_diff(args: argparse.Namespace) -> None:
    _print_changes(_edited_view(args.script).diff(), dry_run=True)


def cmd_apply(args: argparse.Namespace) -> None:
    view = _edited_view(args.script)
    _print_changes(view.sync(dry_run=args.dry_run), dry_run=args.dry_run)


def cmd_show(args: argparse.Namespace) -> None:
    rows = _run(args.script).to_dicts()
    if args.json:
        print(json.dumps(rows, indent=2, default=str, ensure_ascii=False))
    else:
        print(render_table(rows))


def cmd_why(args: argparse.Namespace) -> None:
    view     = _run(args.script)
    row      = view[args.row]
    field    = getattr(row, args.field)
    print(field.why())


def cmd_fields(args: argparse.Namespace) -> None:
    rows = _run(args.script).to_dicts()
    if not rows:
        print("(empty view)")
        return
    for name in rows[0]:
        print(name)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m reflet")
    parser.add_argument(
        "--version", action="version", version=f"reflet {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    script_help = "path to a .py file defining `pipeline`, or a declarative .json spec"

    show_parser = subparsers.add_parser("show", help="run a pipeline and print its view")
    show_parser.add_argument("script", help=script_help)
    show_parser.add_argument(
        "--json", action="store_true", help="print as JSON instead of a tab-separated table"
    )
    show_parser.set_defaults(func=cmd_show)

    why_parser = subparsers.add_parser("why", help="print a field's provenance")
    why_parser.add_argument("script", help=script_help)
    why_parser.add_argument("row", type=int, help="row index in the view")
    why_parser.add_argument("field", help="field name")
    why_parser.set_defaults(func=cmd_why)

    fields_parser = subparsers.add_parser("fields", help="list a view's available fields")
    fields_parser.add_argument("script", help=script_help)
    fields_parser.set_defaults(func=cmd_fields)

    diff_parser = subparsers.add_parser(
        "diff",
        help="run a script's optional edit(view) hook and print what sync() would write",
    )
    diff_parser.add_argument("script", help=script_help)
    diff_parser.set_defaults(func=cmd_diff)

    apply_parser = subparsers.add_parser(
        "apply", help="run a script's optional edit(view) hook, then sync() to the source"
    )
    apply_parser.add_argument("script", help=script_help)
    apply_parser.add_argument(
        "--dry-run", action="store_true", help="print the changes without writing them"
    )
    apply_parser.set_defaults(func=cmd_apply)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (RefletError, ValueError, OSError, IndexError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main(sys.argv[1:])
