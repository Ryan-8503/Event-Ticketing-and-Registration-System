"""Organizer statistics, list export and an administrator audit query."""

import csv
from pathlib import Path

from .attendance import settle_absences
from .db import audit, event, rows
from .domain import Role, RuleError, owned

ATTENDANCE_COLUMNS = (
    "报名编号",
    "姓名",
    "学号",
    "学院",
    "场次",
    "报名类别",
    "到场情况",
)


def spreadsheet_text(value):
    value = str(value)
    if value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


class Insights:
    def __init__(self, db):
        self.db = db

    def summary(self, actor, event_id):
        with self.db.transaction(write=True) as con:
            current = event(con, event_id)
            owned(current, actor)
            settle_absences(con, current, self.db.clock())
            breakdown = rows(
                con,
                """SELECT p.id AS pool_id,s.label AS session,c.label AS category,
                               p.capacity,
                               SUM(CASE WHEN r.state='registered' THEN 1 ELSE 0 END) AS registered,
                               SUM(CASE WHEN r.state='offered' THEN 1 ELSE 0 END) AS held,
                               SUM(CASE WHEN r.state='waiting' THEN 1 ELSE 0 END) AS waiting,
                               SUM(CASE WHEN r.state='registered' AND a.checked_at IS NOT NULL
                                   THEN 1 ELSE 0 END) AS arrived,
                               SUM(CASE WHEN r.state='registered' AND a.absent=1
                                   THEN 1 ELSE 0 END) AS absent
                        FROM pools p JOIN sessions s ON s.id=p.session_id
                        JOIN categories c ON c.id=p.category_id
                        LEFT JOIN registrations r ON r.pool_id=p.id
                        LEFT JOIN attendance a ON a.registration_id=r.id
                        WHERE s.event_id=? GROUP BY p.id ORDER BY s.starts,p.id""",
                (event_id,),
            )
        for row in breakdown:
            row["available"] = row["capacity"] - row["registered"] - row["held"]
        totals = {}
        for key in (
            "capacity",
            "registered",
            "held",
            "waiting",
            "arrived",
            "absent",
            "available",
        ):
            totals[key] = sum(row[key] for row in breakdown)
        return {"event_id": event_id, "totals": totals, "pools": breakdown}

    def roster(self, actor, event_id):
        with self.db.transaction(write=True) as con:
            current = event(con, event_id)
            owned(current, actor)
            settle_absences(con, current, self.db.clock())
            return rows(
                con,
                """SELECT r.id,r.name,r.student_no,r.college,s.label AS session,
                               c.label AS category,CASE
                                 WHEN a.checked_at IS NOT NULL THEN '已到场'
                                 WHEN a.absent=1 THEN '缺席' ELSE '未签到' END AS attendance
                        FROM registrations r JOIN pools p ON p.id=r.pool_id
                        JOIN sessions s ON s.id=p.session_id
                        JOIN categories c ON c.id=p.category_id
                        JOIN attendance a ON a.registration_id=r.id
                        WHERE s.event_id=? AND r.state='registered'
                        ORDER BY s.starts,p.id,r.id""",
                (event_id,),
            )

    def export(self, actor, event_id, destination):
        records = self.roster(actor, event_id)
        path = Path(destination)
        if path.suffix.lower() != ".csv":
            raise RuleError("名单文件应使用 .csv 后缀")
        with path.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(ATTENDANCE_COLUMNS)
            for row in records:
                writer.writerow(spreadsheet_text(value) for value in row.values())
        with self.db.transaction(write=True) as con:
            audit(
                con,
                actor,
                self.db.clock(),
                "roster_export",
                event_id=event_id,
                details=f"rows={len(records)}",
            )
        return len(records)

    def logs(self, actor, *, event_id=None, action="", start=None, end=None, limit=100):
        actor.require(Role.ADMIN, Role.REVIEWER, Role.ORGANIZER)
        if not 1 <= limit <= 1000:
            raise RuleError("日志条数应为 1 至 1000")
        if start is not None and end is not None and start > end:
            raise RuleError("日志时间范围有误")
        with self.db.transaction() as con:
            if actor.role == Role.ORGANIZER:
                if event_id is None:
                    raise RuleError("组织者必须选择自己的活动查询")
                owned(event(con, event_id), actor)
            criteria = []
            values = []
            for sql, value in (
                ("a.event_id=?", event_id),
                ("a.action=?", action or None),
                ("a.created_at>=?", start),
                ("a.created_at<=?", end),
            ):
                if value is not None:
                    criteria.append(sql)
                    values.append(value)
            query = """SELECT a.id,u.account,a.event_id,a.action,a.object_id,a.result,
                              a.details,a.created_at FROM audit a
                       LEFT JOIN users u ON u.id=a.user_id"""
            if criteria:
                query += " WHERE " + " AND ".join(criteria)
            return rows(con, query + " ORDER BY a.id DESC LIMIT ?", (*values, limit))

    def backup(self, actor, destination):
        actor.require(Role.ADMIN)
        with self.db.transaction(write=True) as con:
            audit(con, actor, self.db.clock(), "backup_requested")
        return self.db.backup(destination)
