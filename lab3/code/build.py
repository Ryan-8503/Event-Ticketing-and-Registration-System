"""Compile, test and package the CLI with Python's standard build modules."""

import argparse
import compileall
import shutil
import subprocess
import sys
import zipapp
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent


def run_tests():
    subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-v"],
        cwd=ROOT,
        check=True,
    )


def make_archive(target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="campus_build_") as directory:
        stage = Path(directory)
        shutil.copytree(
            ROOT / "campus",
            stage / "campus",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        zipapp.create_archive(
            stage,
            target,
            main="campus.__main__:main",
            compressed=True,
        )


def main():
    parser = argparse.ArgumentParser(description="Build the campus console app.")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "campus.pyz")
    args = parser.parse_args()
    if not compileall.compile_dir(ROOT / "campus", quiet=1):
        return 1
    print(f"Compiled with Python {sys.version.split()[0]}", flush=True)
    if args.test:
        run_tests()
    make_archive(args.output)
    print(f"Built {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
