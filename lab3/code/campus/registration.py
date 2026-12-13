"""Registration, optional waitlisting and credential issuance."""

from secrets import token_urlsafe

from .db import audit, event, notify, one, pool, quota, registration, rows
from .domain import (
    EventState,
    Role,
    RuleError,
    SignupResult,
    change_registration,
    clean,
    owned,
)
from .domain import (
    RegistrationState as State,
)


class Registrations:
    def __init__(self, db):
        self.db = db

    def _participant_record(self, con, actor, registration_id):
        actor.require(Role.PARTICIPANT)
        row = registration(con, registration_id)
        if row["user_id"] != actor.id:
            raise RuleError("只能操作自己的报名")
        return row

    def _eligible(self, con, user_id, target, now, *, omit_id=None):
        banned = con.execute(
            """SELECT 1 FROM penalties WHERE user_id=? AND revoked_at IS NULL
               AND starts<=? AND (ends IS NULL OR ends>?) LIMIT 1""",
            (user_id, now, now),
        ).fetchone()
        if banned:
            raise RuleError("账号当前不能报名")
        existing = con.execute(
            """SELECT p.session_id,p.category_id FROM registrations r
               JOIN pools p ON p.id=r.pool_id JOIN sessions s ON s.id=p.session_id
               WHERE r.user_id=? AND s.event_id=?
                 AND r.id <> COALESCE(?, -1)
                 AND r.state IN ('registered','waiting','offered')""",
            (user_id, target["event_id"], omit_id),
        )
        for row in existing:
            if row["session_id"] != target["session_id"]:
                raise RuleError("同一活动不能报名多个场次")
            pair = sorted((row["category_id"], target["category_id"]))
            conflict = con.execute(
                "SELECT 1 FROM category_conflicts WHERE low_id=? AND high_id=?", pair
            ).fetchone()
            if row["category_id"] == target["category_id"] or conflict:
                raise RuleError("报名类别重复或互斥")

    def _can_apply(self, con, user_id, target, now, version, *, omit_id=None):
        if now >= target["signup_end"]:
            raise RuleError("活动已截止，报名失败")
        if target["event_state"] != EventState.PUBLISHED:
            raise RuleError("当前活动暂停报名或尚未发布")
        if target["version"] != version:
            raise RuleError("活动版本已变化，请刷新详情后再报名")
        self._eligible(con, user_id, target, now, omit_id=omit_id)

    def apply(self, actor, pool_id, version, request_key):
        request_key = clean(request_key, "请求编号", 80)
        with self.db.logged_write(actor, "signup_rejected", object_id=pool_id) as con:
            actor.require(Role.PARTICIPANT)
            target = pool(con, pool_id)
            now = self.db.clock()
            previous = con.execute(
                "SELECT * FROM signup_requests WHERE user_id=? AND request_key=?",
                (actor.id, request_key),
            ).fetchone()
            if previous:
                if (previous["pool_id"], previous["version"]) != (pool_id, version):
                    raise RuleError("请求编号已用于不同的报名参数")
                audit(
                    con,
                    actor,
                    now,
                    "signup_retry",
                    event_id=target["event_id"],
                    object_id=previous["registration_id"],
                )
                return self._existing_result(con, previous["registration_id"])
            self._expire_pool(con, target, now)
            self._close_applications(con, target, now)
            existing = con.execute(
                """SELECT id FROM registrations WHERE user_id=? AND pool_id=?
                   AND state IN ('applying','registered','waiting','offered')""",
                (actor.id, pool_id),
            ).fetchone()
            if existing:
                row_id = existing["id"]
                result = self._existing_result(con, row_id)
            else:
                result = self._apply_new(con, actor, target, now, version)
            con.execute(
                "INSERT INTO signup_requests VALUES(?,?,?,?,?)",
                (actor.id, request_key, pool_id, version, result.id),
            )
            return result

    def _existing_result(self, con, registration_id):
        previous = registration(con, registration_id)
        return SignupResult(
            previous["id"],
            previous["state"],
            f"已有报名 #{previous['id']}；首次结果：{previous['response']}",
        )

    def _apply_new(self, con, actor, target, now, version):
        pool_id = target["id"]
        row_id = con.execute(
            """INSERT INTO registrations(user_id,pool_id,name,student_no,college,
                                         state,created_at) VALUES(?,?,?,?,?,?,?)""",
            (
                actor.id,
                pool_id,
                actor.name,
                actor.student_no,
                actor.college,
                State.APPLYING,
                now,
            ),
        ).lastrowid
        row = registration(con, row_id)
        try:
            self._can_apply(con, actor.id, target, now, version)
        except RuleError as error:
            state = State.FAILED
            message = str(error)
            change_registration(con, row, state)
        else:
            if self._available(con, target) > 0 and not self._has_queue(con, pool_id):
                self._register(con, row, target, now)
                state = State.REGISTERED
                message = "报名成功"
            else:
                state = State.APPLYING
                message = (
                    f"名额已满或已有候补优先，可用 join-waitlist {row_id} 选择候补"
                )
        con.execute("UPDATE registrations SET response=? WHERE id=?", (message, row_id))
        audit(
            con,
            actor,
            now,
            "signup",
            event_id=target["event_id"],
            object_id=row_id,
            details=message,
            result=state,
        )
        return SignupResult(row_id, state, message)

    def _available(self, con, target):
        return target["capacity"] - sum(quota(con, target["id"]))

    def _has_queue(self, con, pool_id):
        return (
            con.execute(
                "SELECT 1 FROM registrations WHERE pool_id=? AND state='waiting' LIMIT 1",
                (pool_id,),
            ).fetchone()
            is not None
        )

    def _register(self, con, row, target, now):
        change_registration(con, row, State.REGISTERED)
        con.execute(
            "INSERT INTO credentials(registration_id,token) VALUES(?,?)",
            (row["id"], token_urlsafe(18)),
        )
        con.execute("INSERT INTO attendance(registration_id) VALUES(?)", (row["id"],))
        notify(
            con,
            row["user_id"],
            now,
            f"活动「{target['title']}」报名成功；报名编号 #{row['id']}",
        )

    def _close_applications(self, con, target, now):
        if now < target["signup_end"]:
            return 0
        pending = con.execute(
            "SELECT * FROM registrations WHERE pool_id=? AND state='applying'",
            (target["id"],),
        ).fetchall()
        for row in pending:
            change_registration(con, row, State.FAILED)
            audit(
                con,
                None,
                now,
                "signup_close",
                event_id=target["event_id"],
                object_id=row["id"],
                result=State.FAILED,
            )
        return len(pending)

    def join_waitlist(self, actor, registration_id):
        with self.db.transaction(write=True) as con:
            row = self._participant_record(con, actor, registration_id)
            if row["state"] in (State.WAITING, State.OFFERED, State.REGISTERED):
                return SignupResult(registration_id, row["state"], "该请求已处理")
            if row["state"] != State.APPLYING:
                raise RuleError("当前记录不能加入候补")
            target = pool(con, row["pool_id"])
            now = self.db.clock()
            self._can_apply(
                con, actor.id, target, now, target["version"], omit_id=registration_id
            )
            if now >= target["offer_end"]:
                raise RuleError("此场的候补确认期限已结束")
            change_registration(con, row, State.WAITING)
            con.execute(
                "UPDATE registrations SET queued_at=? WHERE id=?",
                (now, registration_id),
            )
            audit(
                con,
                actor,
                now,
                "waitlist_join",
                event_id=target["event_id"],
                object_id=registration_id,
            )
            self._dispatch(con, target, now, 30)
            current = registration(con, registration_id)
            if current["state"] == State.OFFERED:
                return SignupResult(registration_id, State.OFFERED, "已有空位，请确认")
            return SignupResult(registration_id, State.WAITING, "已加入候补")

    def decline_waitlist(self, actor, registration_id):
        with self.db.transaction(write=True) as con:
            row = self._participant_record(con, actor, registration_id)
            if row["state"] != State.APPLYING:
                raise RuleError("当前记录不在等待候补选择的阶段")
            target = pool(con, row["pool_id"])
            change_registration(con, row, State.FAILED)
            audit(
                con,
                actor,
                self.db.clock(),
                "waitlist_decline",
                event_id=target["event_id"],
                object_id=registration_id,
            )
            return SignupResult(registration_id, State.FAILED, "已拒绝加入候补")

    def _expire_pool(self, con, target, now):
        expired = con.execute(
            """SELECT r.* FROM registrations r JOIN offers o ON o.registration_id=r.id
               WHERE r.pool_id=? AND o.state='open' AND o.deadline<=?""",
            (target["id"], now),
        ).fetchall()
        for row in expired:
            change_registration(con, row, State.CANCELLED)
            con.execute(
                "UPDATE offers SET state='expired' WHERE registration_id=? AND state='open'",
                (row["id"],),
            )
            audit(
                con,
                None,
                now,
                "offer_expire",
                event_id=target["event_id"],
                object_id=row["id"],
            )
            notify(con, row["user_id"], now, f"候补机会 #{row['id']} 已过期")
        return len(expired)

    def _dispatch(self, con, target, now, minutes):
        if target["event_state"] != EventState.PUBLISHED or now >= target["offer_end"]:
            return 0
        count = 0
        deadline = min(now + minutes * 60, target["offer_end"])
        candidates = con.execute(
            """SELECT r.* FROM registrations r WHERE r.pool_id=? AND r.state='waiting'
               ORDER BY (SELECT MIN(a.id) FROM audit a
                         WHERE a.action='waitlist_join' AND a.object_id=r.id),r.id""",
            (target["id"],),
        ).fetchall()
        remaining = self._available(con, target)
        for row in candidates:
            if count >= remaining:
                break
            try:
                self._eligible(con, row["user_id"], target, now, omit_id=row["id"])
            except RuleError as error:
                change_registration(con, row, State.CANCELLED)
                audit(
                    con,
                    None,
                    now,
                    "waitlist_ineligible",
                    event_id=target["event_id"],
                    object_id=row["id"],
                    details=str(error),
                    result="rejected",
                )
                notify(con, row["user_id"], now, f"候补 #{row['id']}：{error}")
                continue
            change_registration(con, row, State.OFFERED)
            con.execute(
                """INSERT INTO offers(registration_id,created_at,deadline,state)
                   VALUES(?,?,?,'open')""",
                (row["id"], now, deadline),
            )
            audit(
                con,
                None,
                now,
                "offer_send",
                event_id=target["event_id"],
                object_id=row["id"],
            )
            notify(
                con,
                row["user_id"],
                now,
                f"「{target['title']}」有候补名额，请打开我的报名确认 #{row['id']}",
            )
            count += 1
        return count

    def dispatch(self, actor, pool_id, minutes=30):
        if not 1 <= minutes <= 1440:
            raise RuleError("确认时长须为 1 至 1440 分钟")
        with self.db.transaction(write=True) as con:
            target = pool(con, pool_id)
            owned(target, actor)
            now = self.db.clock()
            expired = self._expire_pool(con, target, now)
            offered = self._dispatch(con, target, now, minutes)
            audit(
                con,
                actor,
                now,
                "offer_batch",
                event_id=target["event_id"],
                object_id=pool_id,
                details=f"expired={expired}; offered={offered}",
            )
            return {"expired": expired, "offered": offered}

    def confirm(self, actor, registration_id):
        with self.db.transaction(write=True) as con:
            row = self._participant_record(con, actor, registration_id)
            if row["state"] == State.REGISTERED:
                return SignupResult(registration_id, State.REGISTERED, "已经报名成功")
            target = pool(con, row["pool_id"])
            now = self.db.clock()
            self._expire_pool(con, target, now)
            row = registration(con, registration_id)
            if row["state"] != State.OFFERED:
                return SignupResult(registration_id, row["state"], "没有有效的候补机会")
            if target["event_state"] != EventState.PUBLISHED:
                raise RuleError("活动目前不可确认候补")
            self._eligible(con, actor.id, target, now, omit_id=registration_id)
            offer = one(
                con,
                "SELECT id FROM offers WHERE registration_id=? AND state='open'",
                (registration_id,),
                "没有有效的候补机会",
            )
            con.execute("UPDATE offers SET state='accepted' WHERE id=?", (offer["id"],))
            self._register(con, row, target, now)
            audit(
                con,
                actor,
                now,
                "offer_accept",
                event_id=target["event_id"],
                object_id=registration_id,
            )
            return SignupResult(registration_id, State.REGISTERED, "已确认候补名额")

    def cancel(self, actor, registration_id):
        with self.db.logged_write(
            actor, "signup_cancel_rejected", object_id=registration_id
        ) as con:
            row = self._participant_record(con, actor, registration_id)
            if row["state"] == State.CANCELLED:
                return SignupResult(
                    registration_id, State.CANCELLED, "已取消，无需重复处理"
                )
            if row["state"] not in (State.WAITING, State.OFFERED, State.REGISTERED):
                raise RuleError("当前报名状态无法取消")
            target = pool(con, row["pool_id"])
            now = self.db.clock()
            checked = con.execute(
                "SELECT checked_at FROM attendance WHERE registration_id=?",
                (registration_id,),
            ).fetchone()
            if checked and checked["checked_at"] is not None:
                raise RuleError("已签到，不能取消")
            if now > target["cancel_end"]:
                raise RuleError("已过取消期限")
            change_registration(con, row, State.CANCELLED)
            con.execute(
                "UPDATE credentials SET valid=0 WHERE registration_id=?",
                (registration_id,),
            )
            con.execute(
                "UPDATE offers SET state='declined' WHERE registration_id=? AND state='open'",
                (registration_id,),
            )
            audit(
                con,
                actor,
                now,
                "signup_cancel",
                event_id=target["event_id"],
                object_id=registration_id,
            )
            if row["state"] in (State.OFFERED, State.REGISTERED):
                self._dispatch(con, target, now, 30)
            return SignupResult(registration_id, State.CANCELLED, "已取消报名")

    def mine(self, actor):
        actor.require(Role.PARTICIPANT)
        with self.db.transaction(write=True) as con:
            now = self.db.clock()
            ids = con.execute(
                """SELECT DISTINCT pool_id FROM registrations
                   WHERE user_id=? AND state IN ('applying','offered')""",
                (actor.id,),
            ).fetchall()
            for row in ids:
                target = pool(con, row["pool_id"])
                self._expire_pool(con, target, now)
                self._close_applications(con, target, now)
            return rows(
                con,
                """SELECT r.id,e.id AS event_id,e.title,s.label AS session,
                          c.label AS category,r.state,r.response,o.deadline,
                          a.checked_at,a.absent
                   FROM registrations r JOIN pools p ON p.id=r.pool_id
                   JOIN sessions s ON s.id=p.session_id
                   JOIN events e ON e.id=s.event_id
                   JOIN categories c ON c.id=p.category_id
                   LEFT JOIN offers o ON o.registration_id=r.id AND o.state='open'
                   LEFT JOIN attendance a ON a.registration_id=r.id
                   WHERE r.user_id=? ORDER BY r.id DESC""",
                (actor.id,),
            )

    def credential(self, actor, registration_id):
        with self.db.transaction() as con:
            row = self._participant_record(con, actor, registration_id)
            target = pool(con, row["pool_id"])
            if row["state"] != State.REGISTERED or target["ends"] <= self.db.clock():
                raise RuleError("当前没有有效电子凭证")
            card = one(
                con,
                "SELECT token FROM credentials WHERE registration_id=? AND valid=1",
                (registration_id,),
                "当前没有有效电子凭证",
            )
            return {
                "id": registration_id,
                "token": card["token"],
                "name": row["name"],
                "title": target["title"],
                "session": target["session_label"],
                "starts": target["starts"],
                "category": target["signup_category"],
            }

    def queue(self, actor, pool_id):
        with self.db.transaction(write=True) as con:
            target = pool(con, pool_id)
            owned(target, actor)
            now = self.db.clock()
            self._expire_pool(con, target, now)
            used, held = quota(con, pool_id)
            return {
                "capacity": target["capacity"],
                "occupied": used,
                "held": held,
                "available": target["capacity"] - used - held,
                "queue": rows(
                    con,
                    """SELECT r.id,r.name,r.state,r.queued_at,o.deadline
                            FROM registrations r LEFT JOIN offers o
                            ON o.registration_id=r.id AND o.state='open'
                            WHERE r.pool_id=? AND r.state IN ('waiting','offered')
                            ORDER BY (SELECT MIN(a.id) FROM audit a
                                      WHERE a.action='waitlist_join' AND a.object_id=r.id),r.id""",
                    (pool_id,),
                ),
            }

    def expire_event(self, actor, event_id):
        with self.db.transaction(write=True) as con:
            owned(event(con, event_id), actor)
            ids = rows(
                con,
                """SELECT p.id FROM pools p JOIN sessions s ON p.session_id=s.id
                        WHERE s.event_id=?""",
                (event_id,),
            )
            now = self.db.clock()
            total = 0
            for entry in ids:
                target = pool(con, entry["id"])
                total += self._expire_pool(con, target, now)
                total += self._close_applications(con, target, now)
            return total
