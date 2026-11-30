from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services import arrival
from app.services.common import now_iso, row_to_dict

router = APIRouter(tags=["拧表轨"])


class SlewTick(BaseModel):
    apply_ms: int = 500


@router.get("/拧表")
def list_slews():
    with db() as conn:
        return [row_to_dict(r) for r in conn.execute("SELECT * FROM slew_runs ORDER BY id DESC").fetchall()]


@router.post("/拧表/{ticket_id}")
def run_slew(ticket_id: int, body: SlewTick):
    with db() as conn:
        # 立即拿写锁，双人同时拧末步时后到者看到的是已提交口径而非旧快照
        conn.execute("BEGIN IMMEDIATE")
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        if t["status"] != "在途":
            raise HTTPException(409, "校时单不在途")
        if t["mode"] != "缓变":
            raise HTTPException(409, "本单不是缓变模式")
        rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
        d = conn.execute("SELECT * FROM devices WHERE id=?", (t["device_id"],)).fetchone()
        remain = t["target_ms"] - d["local_ms"]
        if remain == 0:
            # 末笔已写过：重复拧（含并发的第二人）不得再产生到站/收口副作用
            raise HTTPException(409, "已到末笔 remain_ms=0，拒绝重复拧")
        delta = body.apply_ms if remain > 0 else -body.apply_ms
        if abs(delta) > abs(remain):
            delta = remain
        new_local = d["local_ms"] + delta
        new_remain = t["target_ms"] - new_local
        conn.execute("UPDATE devices SET local_ms=? WHERE id=?", (new_local, d["id"]))
        conn.execute(
            "INSERT INTO slew_runs(ticket_id, rate_ppm, remain_ms, at, result) VALUES (?,?,?,?,?)",
            (ticket_id, rules["slew_rate_ppm"], new_remain, now_iso(), "拧表推进"),
        )
        outcome = None
        if new_remain == 0:
            # 末笔：同一事务走进站分叉，中途失败整笔回滚到拧末笔前
            outcome = arrival.finalize_on_arrival(conn, ticket_id)
        t2 = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        d2 = conn.execute("SELECT * FROM devices WHERE id=?", (t["device_id"],)).fetchone()
        last = conn.execute(
            "SELECT * FROM slew_runs WHERE ticket_id=? ORDER BY id DESC LIMIT 1", (ticket_id,)
        ).fetchone()
        return {
            "拧表": row_to_dict(last),
            "校时单": row_to_dict(t2),
            "设备": row_to_dict(d2),
            "到站口径": outcome[0] if outcome else None,
            "到站动作": outcome[1] if outcome else None,
            "已终态": t2["status"] != "在途",
            "有收口痕": arrival.has_close_trace(conn, ticket_id),
        }
