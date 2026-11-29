"""Domain states, authorization helpers and shared validation."""

import time
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Role(StrEnum):
    PARTICIPANT = "participant"
    ORGANIZER = "organizer"
    CHECKER = "checker"
    REVIEWER = "reviewer"
    ADMIN = "admin"


class EventState(StrEnum):
    DRAFT = "draft"
    FIRST = "first_review"
    SECOND = "second_review"
    PUBLISHED = "published"
    CANCELLED = "cancelled"


class ReviewKind(StrEnum):
    PUBLISH = "publish"
    UPDATE = "update"
    CANCEL = "cancel"


class RegistrationState(StrEnum):
    APPLYING = "applying"
    REGISTERED = "registered"
    WAITING = "waiting"
    OFFERED = "offered"
    FAILED = "failed"
    CANCELLED = "cancelled"


TRANSITIONS = {
    RegistrationState.APPLYING: {
        RegistrationState.REGISTERED,
        RegistrationState.WAITING,
        RegistrationState.FAILED,
    },
    RegistrationState.WAITING: {
        RegistrationState.OFFERED,
        RegistrationState.CANCELLED,
    },
    RegistrationState.OFFERED: {
        RegistrationState.REGISTERED,
        RegistrationState.CANCELLED,
    },
    RegistrationState.REGISTERED: {RegistrationState.CANCELLED},
    RegistrationState.FAILED: set(),
    RegistrationState.CANCELLED: set(),
}


class RuleError(Exception):
    """A rejected operation with a message suitable for the console."""


@dataclass(frozen=True, slots=True)
class Actor:
    id: int
    account: str
    role: Role
    name: str
    student_no: str
    college: str

    def require(self, *roles):
        if self.role not in roles:
            raise RuleError("当前角色无权执行此操作")


@dataclass(frozen=True, slots=True)
class SignupResult:
    id: int
    state: str
    message: str


def unix_now():
    return int(time.time())


def parse_time(value):
    """Interpret a date without an offset using the computer's local zone."""
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except (ValueError, OverflowError, OSError) as error:
        raise RuleError("时间格式示例：2026-12-01T14:00") from error


def show_time(value):
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")


def clean(value, label, limit=120):
    value = value.strip()
    if not value or len(value) > limit:
        raise RuleError(f"{label}须为 1 至 {limit} 个字符")
    return value


def require_order(start, end, signup_end, cancel_end, offer_end):
    if not signup_end <= cancel_end <= start < end:
        raise RuleError("时间关系应为：报名截止 ≤ 取消截止 ≤ 开始 < 结束")
    if offer_end > start - 1800:
        raise RuleError("候补确认截止不得晚于场次开始前半小时")


def owned(row, actor):
    actor.require(Role.ORGANIZER)
    if row["organizer_id"] != actor.id:
        raise RuleError("只能管理自己发起的活动")


def change_registration(con, row, target):
    source = RegistrationState(row["state"])
    if target not in TRANSITIONS[source]:
        raise RuleError(f"不允许将报名从 {source} 转为 {target}")
    con.execute(
        "UPDATE registrations SET state = ? WHERE id = ?",
        (target, row["id"]),
    )
