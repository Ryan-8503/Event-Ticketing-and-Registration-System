"""Scan baseline, temporary benign mutations, or fixed source with pinned analyzers."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CODE = ROOT / "lab3" / "code"
OUTPUT = Path(__file__).resolve().parent

MUTATIONS = (
    ("return show_time(value)", "return show_tim(value)", "S1: unknown time formatter"),
    (
        '"draft": "草稿",',
        '"draft": "草稿",\n    "draft": "已发布",',
        "S2: repeated translation key",
    ),
    ("self.parser.print_help()", "show()", "S3: missing display argument"),
)
PYLINT_CHECKS = (
    "undefined-variable,duplicate-key,no-value-for-parameter,"
    "unsubscriptable-object,unsupported-membership-test,unused-variable,"
    "unused-argument,unused-import,wrong-exception-operation"
)


def scan(code, label):
    specs = {
        "Pylint": [
            sys.executable,
            "-m",
            "pylint",
            "--disable=all",
            f"--enable={PYLINT_CHECKS}",
            "--output-format=json2",
            "campus",
        ],
        "Ruff": [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "F,B",
            "--output-format",
            "json",
            "campus",
        ],
    }
    for name, command in specs.items():
        result = subprocess.run(
            command, cwd=code, capture_output=True, encoding="utf-8", check=False
        )
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="")
        parsed = json.loads(result.stdout)
        entries = parsed["messages"] if name == "Pylint" else parsed
        if name == "Pylint":
            for entry in entries:
                entry["absolutePath"] = entry["path"]
        else:
            for entry in entries:
                entry["filename"] = Path(entry["filename"]).relative_to(code).as_posix()
                fix = entry.get("fix")
                if fix:
                    for edit in fix["edits"]:
                        if "filename" in edit:
                            edit["filename"] = Path(edit["filename"]).name
        target = OUTPUT / name / f"{label}_raw.json"
        target.write_text(
            json.dumps(parsed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"{name} | {label} | {len(entries)} reports")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["baseline", "seeded", "fixed"])
    parser.add_argument("--code", type=Path, default=DEFAULT_CODE)
    args = parser.parse_args()
    code = args.code.resolve()
    if args.phase != "seeded":
        scan(code, args.phase)
        return
    with TemporaryDirectory(prefix="lab4_mutations_") as area:
        candidate = Path(area) / "code"
        shutil.copytree(
            code / "campus",
            candidate / "campus",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        path = candidate / "campus/console.py"
        data = path.read_text(encoding="utf-8")
        for old, new, label in MUTATIONS:
            if data.count(old) != 1:
                raise SystemExit(f"Cannot locate {label}")
            data = data.replace(old, new, 1)
        path.write_text(data, encoding="utf-8")
        scan(candidate, args.phase)


if __name__ == "__main__":
    main()
