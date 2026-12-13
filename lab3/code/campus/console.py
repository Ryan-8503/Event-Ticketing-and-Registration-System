"""Interactive terminal client for the campus activity prototype."""

import argparse
import json
import shlex
import sqlite3
import sys
from getpass import getpass

from .accounts import Accounts
from .attendance import Attendance
from .discipline import Discipline
from .domain import Role, RuleError, parse_time, show_time
from .events import Events
from .insights import Insights
from .registration import Registrations

TIME_FIELDS = {
    "starts",
    "ends",
    "signup_end",
    "cancel_end",
    "offer_end",
    "deadline",
    "created_at",
    "checked_at",
    "queued_at",
    "read_at",
    "submitted_at",
    "decided_at",
    "revoked_at",
}
STATE_LABELS = {
    "draft": "草稿",
    "first_review": "待二级初审",
    "second_review": "待一级复审",
    "published": "已发布",
    "cancelled": "已取消",
    "applying": "申请报名",
    "registered": "报名成功",
    "waiting": "候补中",
    "offered": "候补确认中",
    "failed": "报名失败",
    "first": "待二级初审",
    "second": "待一级复审",
    "approved": "已通过",
    "rejected": "已驳回",
    "pending": "待处理",
    "accepted": "已接受",
    "expired": "已逾期",
}


class ConsoleParser(argparse.ArgumentParser):
    def error(self, message):
        raise RuleError(message + "；输入 help 查看命令")

    def exit(self, status=0, message=None):
        if message:
            print(message, end="")
        raise ReturnToPrompt


class ReturnToPrompt(Exception):
    """Return from the help command without shutting down the shell."""


def convert_time(text):
    try:
        return parse_time(text)
    except RuleError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def display_value(name, value):
    if value is None:
        return "—"
    if name in TIME_FIELDS:
        return show_time(value)
    if name in ("stage", "state", "event_state", "appeal_state", "result"):
        return STATE_LABELS.get(value, value)
    return value


def _display_tree(value):
    if isinstance(value, dict):
        return {
            name: _display_tree(entry)
            if isinstance(entry, (list, dict))
            else display_value(name, entry)
            for name, entry in value.items()
        }
    if isinstance(value, list):
        return [_display_tree(entry) for entry in value]
    return value


def show(value):
    if value is None:
        print("操作完成。")
    elif isinstance(value, (list, dict)):
        if isinstance(value, list):
            if not value:
                print("无记录。")
            for row in value:
                fields = _display_tree(row)
                print("  ".join(f"{key}={val}" for key, val in fields.items()))
        else:
            print(json.dumps(_display_tree(value), indent=2, ensure_ascii=False))
    elif hasattr(value, "message"):
        print(f"#{value.id} | {display_value('state', value.state)} | {value.message}")
    else:
        print(value)


class Console:
    def __init__(self, db):
        self.accounts = Accounts(db)
        self.events = Events(db)
        self.reg = Registrations(db)
        self.attendance = Attendance(db)
        self.discipline = Discipline(db)
        self.insights = Insights(db)
        self.actor = None
        self.parser = ConsoleParser(prog="", description="校园活动票务与报名系统")
        self.actions = self.parser.add_subparsers(dest="command", required=True)
        self.handlers = {}
        self._account_commands()
        self._event_commands()
        self._registration_commands()
        self._attendance_commands()
        self._governance_commands()

    def command(self, name, help_text, call, *fields, anonymous=False):
        parser = self.actions.add_parser(name, help=help_text, description=help_text)
        self.handlers[name] = (call, anonymous)
        for field in fields:
            if isinstance(field, tuple):
                argument, options = field
                parser.add_argument(argument, **options)
            else:
                parser.add_argument(field)
        return parser

    def _account_commands(self):
        self.command("login", "登录指定账号", self.login, "account", anonymous=True)
        self.command("logout", "注销当前账号", self.logout)
        self.command("whoami", "显示当前身份", self.whoami)
        self.command("users", "管理员查看用户", self.accounts.list)
        self.command(
            "create-user",
            "管理员添加账号",
            self.create_user,
            "account",
            ("role", {"choices": list(Role)}),
            "name",
            ("--student-no", {"default": ""}),
            ("--college", {"default": ""}),
        )
        self.command(
            "inbox",
            "查看站内通知",
            self.accounts.inbox,
            ("--unread", {"action": "store_true"}),
        )
        self.command(
            "read", "标记通知为已读", self.accounts.mark_read, integer("message_id")
        )

    def _event_commands(self):
        event_fields = ("title", "category", "description", "location", location_kind())
        self.command("new-event", "创建活动草稿", self.events.create, *event_fields)
        self.command(
            "edit-draft",
            "更新草稿内容",
            self.events.edit_draft,
            integer("event_id"),
            *event_fields,
        )
        self.command(
            "session",
            "新增场次及截止时间",
            self.events.add_session,
            integer("event_id"),
            "label",
            time_arg("starts"),
            time_arg("ends"),
            time_arg("signup_end"),
            time_arg("cancel_end"),
            time_arg("offer_end"),
        )
        self.command(
            "category",
            "新增报名类别",
            self.events.add_category,
            integer("event_id"),
            "label",
        )
        self.command(
            "ticket-type",
            "新增免费票种",
            self.events.add_ticket,
            integer("event_id"),
            "label",
        )
        self.command(
            "pool",
            "按场次及类别设置名额",
            self.events.add_pool,
            integer("session_id"),
            integer("category_id"),
            integer("capacity"),
        )
        self.command(
            "conflict",
            "声明两个报名类别互斥",
            self.events.add_conflict,
            integer("event_id"),
            integer("first_id"),
            integer("second_id"),
        )
        self.command(
            "assign",
            "授权活动检票员",
            self.events.assign_checker,
            integer("event_id"),
            "account",
        )
        self.command(
            "revoke",
            "取消活动检票授权",
            self.events.revoke_checker,
            integer("event_id"),
            "account",
        )
        self.command(
            "find",
            "按名称、地点、活动类别和日期查询",
            self.events.search,
            ("--text", {"default": ""}),
            ("--category", {"default": ""}),
            ("--kind", {"choices": ["inside", "outside"], "default": ""}),
            time_arg("--start"),
            time_arg("--end"),
            ("--mine", {"action": "store_true"}),
        )
        self.command(
            "detail",
            "查看活动、场次、免费票种和可报名名额",
            self.events.details,
            integer("event_id"),
        )
        self.command(
            "submit",
            "提交活动发布、修改或取消审核",
            self.events.submit,
            integer("event_id"),
            ("kind", {"choices": ["publish", "update", "cancel"]}),
            ("--title", {}),
            ("--location", {}),
            integer("--pool-id"),
            integer("--capacity"),
        )
        self.command(
            "reviews",
            "列出审核申请",
            self.events.reviews,
            ("--all-stages", {"action": "store_true"}),
        )
        self.command(
            "review",
            "查看审核申请、拟修改内容及决定",
            self.events.review_detail,
            integer("review_id"),
        )
        self.command(
            "decide",
            "初审或复审",
            self.review_decision,
            integer("review_id"),
            decision_arg(),
            ("--reason", {"default": ""}),
        )

    def _registration_commands(self):
        self.command(
            "apply",
            "报名；版本见 detail；重试沿用原请求编号",
            self.reg.apply,
            integer("pool_id"),
            integer("version"),
            "request_key",
        )
        for name, purpose, action in (
            ("join-waitlist", "满额后本人选择候补", self.reg.join_waitlist),
            ("decline-waitlist", "选择不候补", self.reg.decline_waitlist),
            ("confirm", "接受候补机会", self.reg.confirm),
            ("cancel", "取消报名或候补", self.reg.cancel),
            ("card", "显示本人电子凭证", self.reg.credential),
        ):
            self.command(name, purpose, action, integer("registration_id"))
        self.command("mine", "我的报名和候补确认期限", self.reg.mine)
        self.command(
            "queue", "组织者查看候补和名额", self.reg.queue, integer("pool_id")
        )
        self.command(
            "dispatch",
            "组织者开启下一批候补",
            self.reg.dispatch,
            integer("pool_id"),
            ("--minutes", {"type": int, "default": 30}),
        )
        self.command(
            "sweep",
            "整理场次的已截止申请和逾期机会",
            self.reg.expire_event,
            integer("event_id"),
        )

    def _attendance_commands(self):
        self.command(
            "check",
            "输入电子凭证字符串验票",
            self.attendance.check,
            integer("pool_id"),
            "token",
        )
        self.command(
            "correct",
            "更正误验票记录",
            self.attendance.correct,
            integer("registration_id"),
            "reason",
        )
        self.command(
            "checks", "查询本人的验票操作", self.attendance.history, integer("event_id")
        )
        self.command(
            "settle",
            "结算活动结束后的缺席记录",
            self.attendance.settle,
            integer("event_id"),
        )
        self.command(
            "stats", "统计名额和到场情况", self.insights.summary, integer("event_id")
        )
        self.command(
            "roster", "报名成功者名单", self.insights.roster, integer("event_id")
        )
        self.command(
            "export",
            "导出到新的 CSV 文件",
            self.insights.export,
            integer("event_id"),
            "destination",
        )

    def _governance_commands(self):
        self.command(
            "logs",
            "按活动、操作、时间查询日志",
            self.insights.logs,
            integer("--event-id"),
            ("--action", {"default": ""}),
            time_arg("--start"),
            time_arg("--end"),
            ("--limit", {"type": int, "default": 100}),
        )
        self.command(
            "penalize",
            "一级管理员依据事实作出禁报决定",
            self.discipline.issue,
            "account",
            "reason",
        )
        self.command("penalties", "查看处罚", self.discipline.list)
        self.command(
            "appeal",
            "本人提交处罚申诉",
            self.discipline.appeal,
            integer("penalty_id"),
            "body",
        )
        self.command(
            "appeals",
            "查看申诉及处理结果",
            self.discipline.appeals,
            ("--pending-only", {"action": "store_true"}),
        )
        self.command(
            "resolve",
            "一级管理员处理申诉",
            self.appeal_decision,
            integer("appeal_id"),
            decision_arg(),
            "reason",
        )
        self.command(
            "backup", "管理员备份数据库到新文件", self.insights.backup, "destination"
        )

    def login(self, account):
        self.actor = self.accounts.login(account, getpass("密码："))
        return self.whoami(self.actor)

    def logout(self, _actor):
        self.actor = None

    def whoami(self, actor):
        return f"{actor.name} / {actor.account} / {actor.role}"

    def create_user(self, actor, account, role, name, student_no, college):
        actor.require(Role.ADMIN)
        password = getpass("新账号密码：")
        if password != getpass("再次输入："):
            raise RuleError("两次密码不一致")
        return self.accounts.create(
            actor, account, password, role, name, student_no, college
        )

    def review_decision(self, actor, review_id, decision, reason):
        return self.events.decide(actor, review_id, decision == "yes", reason)

    def appeal_decision(self, actor, appeal_id, decision, reason):
        return self.discipline.decide(actor, appeal_id, decision == "yes", reason)

    def run(self):
        print("校园活动票务与报名系统。输入 help 查看命令，exit 退出。")
        while True:
            prompt = self.actor.account if self.actor else "guest"
            try:
                line = input(f"{prompt}> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if line in ("exit", "quit"):
                return
            if line in ("help", "?"):
                self.parser.print_help()
                continue
            if not line:
                continue
            try:
                self.run_line(line)
            except ReturnToPrompt:
                pass
            except (RuleError, ValueError, OSError, sqlite3.Error) as error:
                print(f"操作未完成：{error}", file=sys.stderr)
            except EOFError:
                print("\n输入结束，已退出。")
                return
            except KeyboardInterrupt:
                print("\n已中止本次操作。")

    def run_line(self, line):
        lexer = shlex.shlex(line, posix=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        lexer.escape = ""
        values = vars(self.parser.parse_args(list(lexer)))
        name = values.pop("command")
        handler, anonymous = self.handlers[name]
        if anonymous:
            show(handler(**values))
        elif self.actor is None:
            raise RuleError("请先 login 账号")
        else:
            show(handler(self.actor, **values))


def integer(name):
    return name, {"type": int}


def time_arg(name):
    return name, {"type": convert_time}


def decision_arg():
    return "decision", {"choices": ["yes", "no"]}


def location_kind():
    return "kind", {"choices": ["inside", "outside"]}
