"""Credential verification and attendance correction."""

from .db import audit, event, one, pool, rows
from .domain import EventState, Role, RuleError, clean, owned


class Attendance:
    def __init__(self, db):
        self.db = db

    def _authorize(self, con, actor, event_id):
        actor.require(Role.CHECKER)
        one(
            con,
            "SELECT 1 FROM checkers WHERE user_id=? AND event_id=?",
            (actor.id, event_id),
            "你未被分配此活动的检票权限",
        )

    def _is_open(self, con, target, now):
        if not target["version"] or target["event_state"] == EventState.CANCELLED:
            return False
        if not target["starts"] <= now < target["ends"]:
            return False
        pending = con.execute(
            """SELECT 1 FROM reviews WHERE event_id=? AND kind='cancel'
               AND stage IN ('first','second')""",
            (target["event_id"],),
        ).fetchone()
        return not pending

    def check(self, actor, pool_id, token):
        token = clean(token, "电子凭证", 120)
        with self.db.logged_write(actor, "checkin_rejected", object_id=pool_id) as con:
            target = pool(con, pool_id)
            self._authorize(con, actor, target["event_id"])
            now = self.db.clock()
            row = con.execute(
                """SELECT r.id,r.name,r.pool_id,r.state,c.valid,a.checked_at
                   FROM credentials c JOIN registrations r ON r.id=c.registration_id
                   JOIN attendance a ON a.registration_id=r.id WHERE c.token=?""",
                (token,),
            ).fetchone()
            if not self._is_open(con, target, now):
                status, message = "closed", "不在核验时间内，或活动不可核验"
            elif row is None or not row["valid"] or row["state"] != "registered":
                status, message = "invalid", "没有有效报名"
            elif row["pool_id"] != pool_id:
                status, message = "wrong_pool", "此凭证不属于所选场次和类别"
            elif row["checked_at"] is not None:
                status, message = "duplicate", "凭证已验票"
            else:
                status, message = "accepted", "验票成功"
                con.execute(
                    """UPDATE attendance SET checked_at=?,checker_id=?,absent=0
                       WHERE registration_id=?""",
                    (now, actor.id, row["id"]),
                )
            object_id = row["id"] if row and row["pool_id"] == pool_id else None
            audit(
                con,
                actor,
                now,
                "checkin",
                event_id=target["event_id"],
                object_id=object_id,
                details=message,
                result=status,
            )
            result = {"result": status, "message": message}
            if status in ("accepted", "duplicate"):
                result["name"] = row["name"]
                result["checked_at"] = (
                    now if status == "accepted" else row["checked_at"]
                )
            return result

    def correct(self, actor, registration_id, reason):
        reason = clean(reason, "更正原因", 500)
        with self.db.logged_write(
            actor, "checkin_correct_rejected", object_id=registration_id
        ) as con:
            row = one(
                con,
                """SELECT r.pool_id,r.state,a.checked_at FROM attendance a
                   JOIN registrations r ON r.id=a.registration_id
                   WHERE a.registration_id=?""",
                (registration_id,),
                "签到记录不存在",
            )
            target = pool(con, row["pool_id"])
            self._authorize(con, actor, target["event_id"])
            if row["checked_at"] is None or row["state"] != "registered":
                raise RuleError("没有可更正的有效签到")
            now = self.db.clock()
            absent = int(now >= target["ends"])
            con.execute(
                """UPDATE attendance SET checked_at=NULL,checker_id=NULL,absent=?
                   WHERE registration_id=?""",
                (absent, registration_id),
            )
            audit(
                con,
                actor,
                now,
                "checkin_correct",
                event_id=target["event_id"],
                object_id=registration_id,
                details=f"checked_at={row['checked_at']} -> NULL; {reason}",
            )

    def history(self, actor, event_id):
        with self.db.transaction() as con:
            self._authorize(con, actor, event_id)
            return rows(
                con,
                """SELECT id,action,object_id,result,details,created_at
                        FROM audit WHERE event_id=? AND user_id=?
                          AND action IN ('checkin','checkin_correct')
                        ORDER BY id DESC""",
                (event_id, actor.id),
            )

    def settle(self, actor, event_id):
        with self.db.transaction(write=True) as con:
            current = event(con, event_id)
            owned(current, actor)
            return settle_absences(con, current, self.db.clock())


def settle_absences(con, current, now):
    if current["state"] == EventState.CANCELLED:
        return 0
    updated = con.execute(
        """UPDATE attendance SET absent=1 WHERE absent=0 AND checked_at IS NULL
           AND registration_id IN (
               SELECT r.id FROM registrations r JOIN pools p ON p.id=r.pool_id
               JOIN sessions s ON s.id=p.session_id
               WHERE s.event_id=? AND s.ends<=? AND r.state='registered'
           )""",
        (current["id"], now),
    ).rowcount
    if updated:
        audit(
            con,
            None,
            now,
            "attendance_settle",
            event_id=current["id"],
            details=f"absent={updated}",
        )
    return updated
