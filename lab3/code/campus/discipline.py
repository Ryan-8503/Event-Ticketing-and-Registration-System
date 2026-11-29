"""Manually decided penalties and one appeal per decision."""

import calendar
from datetime import UTC, datetime, timedelta

from .db import audit, notify, one, rows
from .domain import Role, RuleError, clean


def penalty_end(now, occurrence):
    """Durations: week, calendar month, three months, year, indefinite."""
    if occurrence >= 5:
        return None
    start = datetime.fromtimestamp(now, UTC)
    if occurrence == 1:
        return int((start + timedelta(days=7)).timestamp())
    months = {2: 1, 3: 3, 4: 12}[occurrence]
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    month += 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return int(start.replace(year=year, month=month, day=day).timestamp())


class Discipline:
    def __init__(self, db):
        self.db = db

    def issue(self, actor, account, reason):
        actor.require(Role.ADMIN)
        reason = clean(reason, "事实依据与处理原因", 1000)
        with self.db.transaction(write=True) as con:
            user = one(
                con,
                "SELECT id FROM users WHERE account=? AND role=?",
                (account, Role.PARTICIPANT),
                "参与者账号不存在",
            )
            now = self.db.clock()
            history = con.execute(
                "SELECT COUNT(*) FROM penalties WHERE user_id=? AND revoked_at IS NULL",
                (user["id"],),
            ).fetchone()[0]
            ends = penalty_end(now, history + 1)
            penalty_id = con.execute(
                """INSERT INTO penalties(user_id,administrator_id,reason,starts,ends)
                   VALUES(?,?,?,?,?)""",
                (user["id"], actor.id, reason, now, ends),
            ).lastrowid
            audit(
                con, actor, now, "penalty_issue", object_id=penalty_id, details=reason
            )
            notify(
                con,
                user["id"],
                now,
                f"收到处罚 #{penalty_id}；可在处罚作出后一周内申诉",
            )
            return penalty_id

    def list(self, actor):
        actor.require(Role.PARTICIPANT, Role.ADMIN)
        sql = """SELECT p.id,u.account,p.reason,p.starts,p.ends,p.revoked_at,
                        a.id AS appeal_id,a.state AS appeal_state
                 FROM penalties p JOIN users u ON u.id=p.user_id
                 LEFT JOIN appeals a ON a.penalty_id=p.id"""
        values = ()
        if actor.role == Role.PARTICIPANT:
            sql += " WHERE p.user_id=?"
            values = (actor.id,)
        with self.db.transaction() as con:
            return rows(con, sql + " ORDER BY p.id DESC", values)

    def appeal(self, actor, penalty_id, body):
        actor.require(Role.PARTICIPANT)
        body = clean(body, "申诉内容", 2000)
        with self.db.transaction(write=True) as con:
            penalty = one(
                con,
                "SELECT * FROM penalties WHERE id=? AND user_id=?",
                (penalty_id, actor.id),
                "找不到本人的处罚",
            )
            previous = con.execute(
                "SELECT id FROM appeals WHERE penalty_id=?", (penalty_id,)
            ).fetchone()
            if previous:
                return previous["id"]
            now = self.db.clock()
            if penalty["revoked_at"] is not None or now > penalty["starts"] + 604800:
                raise RuleError("该处罚已撤销或已过申诉期限")
            appeal_id = con.execute(
                "INSERT INTO appeals(penalty_id,body,submitted_at) VALUES(?,?,?)",
                (penalty_id, body, now),
            ).lastrowid
            audit(con, actor, now, "appeal_create", object_id=appeal_id)
            return appeal_id

    def appeals(self, actor, *, pending_only=False):
        actor.require(Role.ADMIN, Role.PARTICIPANT)
        sql = """SELECT a.id,a.penalty_id,u.account,a.body,a.submitted_at,
                        a.state,a.decision,p.reason
                 FROM appeals a JOIN penalties p ON p.id=a.penalty_id
                 JOIN users u ON u.id=p.user_id WHERE (?=0 OR a.state='pending')"""
        values = [pending_only]
        if actor.role == Role.PARTICIPANT:
            sql += " AND p.user_id=?"
            values.append(actor.id)
        with self.db.transaction() as con:
            return rows(con, sql + " ORDER BY a.id DESC", values)

    def decide(self, actor, appeal_id, approve, reason):
        actor.require(Role.ADMIN)
        reason = clean(reason, "处理意见", 500)
        with self.db.transaction(write=True) as con:
            row = one(
                con,
                """SELECT a.state,a.penalty_id,p.user_id FROM appeals a
                        JOIN penalties p ON p.id=a.penalty_id WHERE a.id=?""",
                (appeal_id,),
                "申诉不存在",
            )
            if row["state"] != "pending":
                raise RuleError("申诉已经处理")
            now = self.db.clock()
            state = "accepted" if approve else "rejected"
            con.execute(
                "UPDATE appeals SET state=?,decision=?,decided_at=? WHERE id=?",
                (state, reason, now, appeal_id),
            )
            if approve:
                con.execute(
                    "UPDATE penalties SET revoked_at=? WHERE id=?",
                    (now, row["penalty_id"]),
                )
            audit(
                con,
                actor,
                now,
                "appeal_decide",
                object_id=appeal_id,
                details=reason,
                result=state,
            )
            notify(con, row["user_id"], now, f"申诉 #{appeal_id} 已处理：{reason}")
            return state
