"""Accounts and inbox operations; password hashes never enter query output."""

import hashlib
import sqlite3
from hmac import compare_digest
from secrets import token_hex

from .db import audit, one, rows
from .domain import Actor, Role, RuleError, clean

ITERATIONS = 300_000


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS
    ).hex()


class Accounts:
    def __init__(self, db):
        self.db = db

    def _create(self, con, account, password, role, name, student_no, college):
        role = Role(role)
        account = clean(account, "账号", 40)
        name = clean(name, "姓名", 40)
        if not 8 <= len(password) <= 128:
            raise RuleError("密码长度须为 8 至 128 个字符")
        if role == Role.PARTICIPANT:
            student_no = clean(student_no, "学号", 32)
            college = clean(college, "学院", 80)
        salt = token_hex(16)
        encoded = f"{salt}${password_hash(password, salt)}"
        try:
            return con.execute(
                """INSERT INTO users(account,password_hash,role,name,student_no,college)
                   VALUES (?,?,?,?,?,?)""",
                (account, encoded, role, name, student_no or None, college),
            ).lastrowid
        except sqlite3.IntegrityError as error:
            raise RuleError("账号或学号已存在") from error

    def bootstrap(self, account, password, name):
        with self.db.transaction(write=True) as con:
            if con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise RuleError("数据库已初始化，请用现有管理员添加账户")
            return self._create(con, account, password, Role.ADMIN, name, "", "")

    def create(self, actor, account, password, role, name, student_no="", college=""):
        actor.require(Role.ADMIN)
        with self.db.transaction(write=True) as con:
            user_id = self._create(
                con, account, password, role, name, student_no, college
            )
            audit(con, actor, self.db.clock(), "create_user", object_id=user_id)
            return user_id

    def login(self, account, password):
        with self.db.transaction() as con:
            user = con.execute(
                "SELECT * FROM users WHERE account = ?", (account.strip(),)
            ).fetchone()
        if not user:
            password_hash(password, "0" * 32)
            raise RuleError("账号或密码错误")
        salt, expected = user["password_hash"].split("$", 1)
        if not compare_digest(password_hash(password, salt), expected):
            raise RuleError("账号或密码错误")
        return Actor(
            user["id"],
            user["account"],
            Role(user["role"]),
            user["name"],
            user["student_no"] or "",
            user["college"],
        )

    def list(self, actor):
        actor.require(Role.ADMIN)
        with self.db.transaction() as con:
            return rows(con, "SELECT id,account,role,name FROM users ORDER BY id")

    def inbox(self, actor, unread=False):
        with self.db.transaction() as con:
            return rows(
                con,
                """SELECT id,content,created_at,read_at FROM notifications
                   WHERE user_id = ? AND (? = 0 OR read_at IS NULL)
                   ORDER BY id DESC""",
                (actor.id, unread),
            )

    def mark_read(self, actor, message_id):
        with self.db.transaction(write=True) as con:
            one(
                con,
                "SELECT id FROM notifications WHERE id=? AND user_id=?",
                (message_id, actor.id),
                "消息不存在",
            )
            con.execute(
                """UPDATE notifications SET read_at = COALESCE(read_at,?)
                   WHERE id = ?""",
                (self.db.clock(), message_id),
            )
