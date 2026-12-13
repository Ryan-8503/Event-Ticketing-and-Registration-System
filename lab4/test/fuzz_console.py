"""Generate ordinary local CLI inputs and check graceful end-of-input handling."""

import argparse
import io
from contextlib import redirect_stdout
from unittest.mock import patch

from campus.console import Console
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.errors import NoSuchExample

ACCOUNTS = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=12)


def run_cancelled_login(account):
    """A user enters a login command and ends input at the password prompt."""
    with (
        patch("builtins.input", side_effect=[f"login {account}"]),
        patch("campus.console.getpass", side_effect=EOFError),
        redirect_stdout(io.StringIO()),
    ):
        Console(None).run()


def unhandled_eof(account):
    try:
        run_cancelled_login(account)
    except EOFError:
        return True
    return False


def main():
    from hypothesis import find

    args = argparse.ArgumentParser()
    args.add_argument("--expect", choices=["failure", "pass"], required=True)
    mode = args.parse_args().expect
    if mode == "failure":
        try:
            sample = find(
                ACCOUNTS,
                unhandled_eof,
                settings=settings(
                    max_examples=100, derandomize=True, database=None, deadline=None
                ),
            )
        except NoSuchExample:
            raise SystemExit("Expected baseline EOFError was not found") from None
        print(f"Reduced local input: login {sample}")
        print("Replay: password prompt receives EOF")
        try:
            run_cancelled_login(sample)
        except EOFError:
            print("Reproduced: unhandled EOFError")
        else:
            raise SystemExit("Baseline unexpectedly passed")
        return

    count = 0

    @settings(max_examples=100, derandomize=True, database=None, deadline=None)
    @given(ACCOUNTS)
    def verify(account):
        nonlocal count
        run_cancelled_login(account)
        count += 1

    verify()
    print(f"Generated and passed: {count} inputs")


if __name__ == "__main__":
    main()
