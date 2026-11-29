"""Event drafts and the two-level review workflow."""

import json
import sqlite3

from .db import POOL_QUERY, audit, event, notify, one, pool, quota, rows
from .domain import (
    EventState,
    RegistrationState,
    ReviewKind,
    Role,
    RuleError,
    change_registration,
    clean,
    owned,
    require_order,
)


class Events:
    def __init__(self, db):
        self.db = db

    def create(self, actor, title, category, description, location, kind):
        actor.require(Role.ORGANIZER)
        values = (
            clean(title, "名称"),
            clean(category, "活动类别", 60),
            clean(description, "说明", 3000),
            clean(location, "地点"),
        )
        if kind not in ("inside", "outside"):
            raise RuleError("地点范围应为 inside 或 outside")
        with self.db.transaction(write=True) as con:
            event_id = con.execute(
                """INSERT INTO events(organizer_id,title,category,description,
                                      location,location_kind)
                   VALUES(?,?,?,?,?,?)""",
                (actor.id, *values, kind),
            ).lastrowid
            audit(con, actor, self.db.clock(), "event_create", event_id=event_id)
            return event_id

    def _draft(self, con, actor, event_id):
        current = event(con, event_id)
        owned(current, actor)
        if current["state"] != EventState.DRAFT:
            raise RuleError("此操作只能在草稿阶段进行")
        return current

    def edit_draft(self, actor, event_id, title, category, description, location, kind):
        values = (
            clean(title, "名称"),
            clean(category, "活动类别", 60),
            clean(description, "说明", 3000),
            clean(location, "地点"),
        )
        if kind not in ("inside", "outside"):
            raise RuleError("地点范围应为 inside 或 outside")
        with self.db.transaction(write=True) as con:
            self._draft(con, actor, event_id)
            con.execute(
                """UPDATE events SET title=?,category=?,description=?,location=?,
                                     location_kind=? WHERE id=?""",
                (*values, kind, event_id),
            )
            audit(con, actor, self.db.clock(), "draft_edit", event_id=event_id)

    def add_session(
        self, actor, event_id, label, starts, ends, signup_end, cancel_end, offer_end
    ):
        label = clean(label, "场次名称", 60)
        require_order(starts, ends, signup_end, cancel_end, offer_end)
        with self.db.transaction(write=True) as con:
            self._draft(con, actor, event_id)
            try:
                session_id = con.execute(
                    """INSERT INTO sessions(event_id,label,starts,ends,signup_end,
                                            cancel_end,offer_end)
                       VALUES(?,?,?,?,?,?,?)""",
                    (event_id, label, starts, ends, signup_end, cancel_end, offer_end),
                ).lastrowid
            except sqlite3.IntegrityError as error:
                raise RuleError("同一活动下场次名称不可重复") from error
            audit(
                con,
                actor,
                self.db.clock(),
                "session_add",
                event_id=event_id,
                object_id=session_id,
            )
            return session_id

    def _add_named(self, actor, event_id, label, *, ticket):
        label = clean(label, "名称", 60)
        sql = (
            "INSERT INTO ticket_types(event_id,label) VALUES(?,?)"
            if ticket
            else "INSERT INTO categories(event_id,label) VALUES(?,?)"
        )
        with self.db.transaction(write=True) as con:
            self._draft(con, actor, event_id)
            try:
                item_id = con.execute(sql, (event_id, label)).lastrowid
            except sqlite3.IntegrityError as error:
                raise RuleError("同一活动下名称不可重复") from error
            action = "ticket_add" if ticket else "category_add"
            audit(
                con,
                actor,
                self.db.clock(),
                action,
                event_id=event_id,
                object_id=item_id,
            )
            return item_id

    def add_category(self, actor, event_id, label):
        return self._add_named(actor, event_id, label, ticket=False)

    def add_ticket(self, actor, event_id, label):
        return self._add_named(actor, event_id, label, ticket=True)

    def add_pool(self, actor, session_id, category_id, capacity):
        if capacity < 1:
            raise RuleError("名额必须为正整数")
        with self.db.transaction(write=True) as con:
            session = one(
                con, "SELECT * FROM sessions WHERE id=?", (session_id,), "场次不存在"
            )
            event_id = session["event_id"]
            self._draft(con, actor, event_id)
            one(
                con,
                "SELECT id FROM categories WHERE id=? AND event_id=?",
                (category_id, event_id),
                "报名类别不属于本活动",
            )
            try:
                pool_id = con.execute(
                    "INSERT INTO pools(session_id,category_id,capacity) VALUES(?,?,?)",
                    (session_id, category_id, capacity),
                ).lastrowid
            except sqlite3.IntegrityError as error:
                raise RuleError("该场次和类别已有名额池") from error
            audit(
                con,
                actor,
                self.db.clock(),
                "pool_add",
                event_id=event_id,
                object_id=pool_id,
            )
            return pool_id

    def add_conflict(self, actor, event_id, first_id, second_id):
        if first_id == second_id:
            raise RuleError("两个类别应不同")
        pair = tuple(sorted((first_id, second_id)))
        with self.db.transaction(write=True) as con:
            self._draft(con, actor, event_id)
            for category_id in pair:
                one(
                    con,
                    "SELECT id FROM categories WHERE id=? AND event_id=?",
                    (category_id, event_id),
                    "报名类别不属于本活动",
                )
            con.execute("INSERT OR IGNORE INTO category_conflicts VALUES(?,?)", pair)
            audit(
                con,
                actor,
                self.db.clock(),
                "category_conflict",
                event_id=event_id,
                details=str(pair),
            )

    def assign_checker(self, actor, event_id, account):
        with self.db.transaction(write=True) as con:
            current = event(con, event_id)
            owned(current, actor)
            if current["state"] == EventState.CANCELLED:
                raise RuleError("活动已经取消")
            checker = one(
                con,
                "SELECT id FROM users WHERE account=? AND role=?",
                (account, Role.CHECKER),
                "检票员账号不存在",
            )
            con.execute(
                "INSERT OR IGNORE INTO checkers VALUES(?,?)", (event_id, checker["id"])
            )
            audit(
                con,
                actor,
                self.db.clock(),
                "checker_assign",
                event_id=event_id,
                object_id=checker["id"],
            )

    def revoke_checker(self, actor, event_id, account):
        with self.db.transaction(write=True) as con:
            owned(event(con, event_id), actor)
            checker = one(
                con,
                "SELECT id FROM users WHERE account=? AND role=?",
                (account, Role.CHECKER),
                "检票员账号不存在",
            )
            result = con.execute(
                "DELETE FROM checkers WHERE event_id=? AND user_id=?",
                (event_id, checker["id"]),
            )
            if result.rowcount != 1:
                raise RuleError("该活动没有授权此检票员")
            audit(
                con,
                actor,
                self.db.clock(),
                "checker_revoke",
                event_id=event_id,
                object_id=checker["id"],
            )

    def details(self, actor, event_id):
        with self.db.transaction() as con:
            current = event(con, event_id)
            if not current["version"] and not self._can_preview(con, actor, current):
                raise RuleError("该活动尚未发布")
            return self._snapshot(con, current)

    def _can_preview(self, con, actor, current):
        if actor.role in (Role.REVIEWER, Role.ADMIN):
            return True
        if actor.id == current["organizer_id"]:
            return True
        return (
            con.execute(
                "SELECT 1 FROM checkers WHERE event_id=? AND user_id=?",
                (current["id"], actor.id),
            ).fetchone()
            is not None
        )

    def _snapshot(self, con, current):
        event_id = current["id"]
        pool_rows = rows(
            con, POOL_QUERY + " WHERE s.event_id=? ORDER BY p.id", (event_id,)
        )
        for entry in pool_rows:
            used, held = quota(con, entry["id"])
            entry["available"] = entry["capacity"] - used - held
        return {
            "event": dict(current),
            "sessions": rows(
                con, "SELECT * FROM sessions WHERE event_id=? ORDER BY id", (event_id,)
            ),
            "categories": rows(
                con, "SELECT id,label FROM categories WHERE event_id=?", (event_id,)
            ),
            "tickets": rows(
                con,
                "SELECT id,label,price FROM ticket_types WHERE event_id=?",
                (event_id,),
            ),
            "pools": pool_rows,
        }

    def search(
        self, actor, *, text="", category="", kind="", start=None, end=None, mine=False
    ):
        if kind and kind not in ("inside", "outside"):
            raise RuleError("地点范围应为 inside 或 outside")
        if start is not None and end is not None and start > end:
            raise RuleError("时间范围有误")
        if mine:
            actor.require(Role.ORGANIZER)
        where = (
            ["e.organizer_id=?"]
            if mine
            else [
                "e.version > 0",
                "e.state <> 'cancelled'",
                "EXISTS (SELECT 1 FROM sessions ss WHERE ss.event_id=e.id AND ss.ends>?)",
            ]
        )
        params = [actor.id] if mine else [self.db.clock()]
        if text:
            where.append("(instr(e.title,?) > 0 OR instr(e.location,?) > 0)")
            params.extend((text, text))
        if category:
            where.append("e.category = ?")
            params.append(category)
        if kind:
            where.append("e.location_kind = ?")
            params.append(kind)
        if start is not None or end is not None:
            timing = ["s.event_id=e.id"]
            if start is not None:
                timing.append("s.starts >= ?")
                params.append(start)
            if end is not None:
                timing.append("s.starts <= ?")
                params.append(end)
            where.append(
                "EXISTS (SELECT 1 FROM sessions s WHERE " + " AND ".join(timing) + ")"
            )
        sql = """SELECT e.id,e.title,e.category,e.location,e.state,e.version
                 FROM events e WHERE """
        with self.db.transaction() as con:
            return rows(con, sql + " AND ".join(where) + " ORDER BY e.id", params)

    def submit(
        self,
        actor,
        event_id,
        kind,
        *,
        title=None,
        location=None,
        pool_id=None,
        capacity=None,
    ):
        kind = ReviewKind(kind)
        with self.db.transaction(write=True) as con:
            current = event(con, event_id)
            owned(current, actor)
            expected = (
                EventState.DRAFT if kind == ReviewKind.PUBLISH else EventState.PUBLISHED
            )
            if current["state"] != expected:
                raise RuleError("当前活动状态不能提交此类审核")
            now = self.db.clock()
            proposed = {}
            if kind == ReviewKind.PUBLISH:
                self._validate_publish(con, event_id, now)
            if kind == ReviewKind.UPDATE:
                proposed = self._propose_update(
                    con, current, title, location, pool_id, capacity
                )
            review_id = con.execute(
                """INSERT INTO reviews(event_id,kind,proposed,previous_state,stage,
                                       created_at) VALUES(?,?,?,?,'first',?)""",
                (
                    event_id,
                    kind,
                    json.dumps(proposed, ensure_ascii=False),
                    current["state"],
                    now,
                ),
            ).lastrowid
            con.execute(
                "UPDATE events SET state=? WHERE id=?", (EventState.FIRST, event_id)
            )
            audit(
                con,
                actor,
                now,
                "review_submit",
                event_id=event_id,
                object_id=review_id,
                details=kind,
            )
            return review_id

    def _validate_publish(self, con, event_id, now):
        one(
            con,
            "SELECT id FROM ticket_types WHERE event_id=?",
            (event_id,),
            "请先设置免费票种",
        )
        one(
            con, "SELECT id FROM sessions WHERE event_id=?", (event_id,), "请先设置场次"
        )
        problem = con.execute(
            """SELECT s.label FROM sessions s WHERE s.event_id=?
               AND (s.signup_end<=? OR NOT EXISTS (
                   SELECT 1 FROM pools p WHERE p.session_id=s.id
               ))""",
            (event_id, now),
        ).fetchone()
        if problem:
            raise RuleError(f"场次缺少名额或已经截止：{problem['label']}")

    def _propose_update(self, con, current, title, location, pool_id, capacity):
        proposed = {}
        for key, value, label in (
            ("title", title, "名称"),
            ("location", location, "地点"),
        ):
            if value is not None:
                value = clean(value, label)
                if value != current[key]:
                    proposed[key] = value
        if (pool_id is None) != (capacity is None):
            raise RuleError("修改名额时需同时提供名额池编号和新容量")
        if pool_id is not None:
            entry = pool(con, pool_id)
            if entry["event_id"] != current["id"]:
                raise RuleError("该名额池不属于活动")
            if capacity < max(1, sum(quota(con, pool_id))):
                raise RuleError("新容量不能低于已报名及保留名额")
            if capacity != entry["capacity"]:
                proposed["pool_id"] = pool_id
                proposed["capacity"] = capacity
        if not proposed:
            raise RuleError("没有需要审核的修改")
        return proposed

    def reviews(self, actor, *, all_stages=False):
        if actor.role == Role.ORGANIZER:
            condition = "e.organizer_id = ?"
            values = (actor.id,)
        else:
            actor.require(Role.REVIEWER, Role.ADMIN)
            stage = "first" if actor.role == Role.REVIEWER else "second"
            condition = "1=1" if all_stages else "r.stage=?"
            values = () if all_stages else (stage,)
        with self.db.transaction() as con:
            return rows(
                con,
                """SELECT r.id,r.event_id,e.title,r.kind,r.stage,r.created_at
                        FROM reviews r JOIN events e ON e.id=r.event_id WHERE """
                + condition
                + " ORDER BY r.id DESC",
                values,
            )

    def review_detail(self, actor, review_id):
        with self.db.transaction() as con:
            request = self._review(con, review_id)
            current = event(con, request["event_id"])
            if actor.role == Role.ORGANIZER:
                owned(current, actor)
            else:
                actor.require(Role.REVIEWER, Role.ADMIN)
            return {
                "request": dict(request),
                "event": self._snapshot(con, current),
                "decisions": rows(
                    con,
                    "SELECT * FROM decisions WHERE review_id=? ORDER BY level DESC",
                    (review_id,),
                ),
            }

    def _review(self, con, review_id):
        return one(
            con, "SELECT * FROM reviews WHERE id=?", (review_id,), "审核申请不存在"
        )

    def decide(self, actor, review_id, approved, reason=""):
        level = 2 if actor.role == Role.REVIEWER else 1
        stage = "first" if level == 2 else "second"
        reason = clean(reason, "驳回理由", 500) if not approved else reason.strip()
        with self.db.logged_write(actor, "review_rejected", object_id=review_id) as con:
            actor.require(Role.REVIEWER, Role.ADMIN)
            request = self._review(con, review_id)
            if request["stage"] != stage:
                raise RuleError("审核不在你的处理阶段")
            current = event(con, request["event_id"])
            now = self.db.clock()
            con.execute(
                "INSERT INTO decisions VALUES(?,?,?,?,?,?)",
                (review_id, level, actor.id, bool(approved), reason, now),
            )
            if not approved:
                next_stage = "rejected"
                next_state = request["previous_state"]
            elif level == 2:
                next_stage = "second"
                next_state = EventState.SECOND
            else:
                next_stage = "approved"
                next_state = self._apply_approval(con, request, current, now)
            con.execute(
                "UPDATE reviews SET stage=? WHERE id=?", (next_stage, review_id)
            )
            con.execute(
                "UPDATE events SET state=? WHERE id=?", (next_state, current["id"])
            )
            audit(
                con,
                actor,
                now,
                "review_decide",
                event_id=current["id"],
                object_id=review_id,
                details=f"level={level}; {reason}",
                result=next_stage,
            )
            notify(
                con,
                current["organizer_id"],
                now,
                f"审核 #{review_id}：{next_stage} {reason}".rstrip(),
            )
            return next_stage

    def _apply_approval(self, con, request, current, now):
        event_id = current["id"]
        kind = ReviewKind(request["kind"])
        if kind == ReviewKind.CANCEL:
            self._cancel_activity(con, current, now)
            return EventState.CANCELLED
        if kind == ReviewKind.PUBLISH:
            self._validate_publish(con, event_id, now)
        if kind == ReviewKind.UPDATE:
            self._apply_update(con, current, json.loads(request["proposed"]))
        con.execute(
            "UPDATE events SET version=version+1,state=? WHERE id=?",
            (EventState.PUBLISHED, event_id),
        )
        published = event(con, event_id)
        snapshot = self._snapshot(con, published)
        con.execute(
            "INSERT INTO event_versions VALUES(?,?,?,?)",
            (
                event_id,
                published["version"],
                json.dumps(snapshot, ensure_ascii=False),
                now,
            ),
        )
        return EventState.PUBLISHED

    def _apply_update(self, con, current, proposed):
        con.execute(
            "UPDATE events SET title=?, location=? WHERE id=?",
            (
                proposed.get("title", current["title"]),
                proposed.get("location", current["location"]),
                current["id"],
            ),
        )
        if "pool_id" in proposed:
            pool_id = proposed["pool_id"]
            if proposed["capacity"] < sum(quota(con, pool_id)):
                raise RuleError("当前占额超过拟批准的新容量")
            con.execute(
                "UPDATE pools SET capacity=? WHERE id=?",
                (proposed["capacity"], pool_id),
            )

    def _cancel_activity(self, con, current, now):
        affected = con.execute(
            """SELECT r.* FROM registrations r
               JOIN pools p ON p.id=r.pool_id JOIN sessions s ON s.id=p.session_id
               WHERE s.event_id=? AND r.state IN ('applying','registered','waiting','offered')""",
            (current["id"],),
        ).fetchall()
        users = set()
        for entry in affected:
            state = (
                RegistrationState.FAILED
                if entry["state"] == RegistrationState.APPLYING
                else RegistrationState.CANCELLED
            )
            change_registration(con, entry, state)
            con.execute(
                "UPDATE credentials SET valid=0 WHERE registration_id=?", (entry["id"],)
            )
            con.execute(
                "UPDATE offers SET state='void' WHERE registration_id=? AND state='open'",
                (entry["id"],),
            )
            users.add(entry["user_id"])
        for user_id in users:
            notify(con, user_id, now, f"活动「{current['title']}」已取消，原资格已失效")
