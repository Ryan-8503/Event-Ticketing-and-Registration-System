"""Command-line startup for python -m campus."""

import argparse
import sqlite3
import sys
from getpass import getpass

from .accounts import Accounts
from .console import Console
from .db import Database
from .demo import announce, seed, walkthrough
from .domain import RuleError


def main():
    parser = argparse.ArgumentParser(description="校园活动票务与报名系统")
    parser.add_argument("--db", default="campus.sqlite3", help="SQLite 文件路径")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("shell", help="打开交互终端（默认）")
    init = commands.add_parser("init", help="建立数据库并设置首个管理员")
    init.add_argument("account")
    init.add_argument("name")
    commands.add_parser("demo-init", help="为一个空数据库创建演示账号和活动")
    commands.add_parser("demo", help="在临时库执行完整演示")
    args = parser.parse_args()
    try:
        if args.command == "demo":
            walkthrough()
            return 0
        db = Database(args.db)
        db.initialize()
        if args.command == "init":
            password = getpass("管理员密码：")
            if password != getpass("再次输入："):
                raise RuleError("两次密码不一致")
            Accounts(db).bootstrap(args.account, password, args.name)
            print("管理员已建立。")
        elif args.command == "demo-init":
            announce(seed(db))
        else:
            Console(db).run()
    except (RuleError, OSError, sqlite3.Error) as error:
        print(f"操作未完成：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
