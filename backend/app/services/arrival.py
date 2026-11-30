"""到站触发与终态口径。

硬约束：remain_ms=0 之后单是否已终态，全系统只许一种口径，由
``clock_rules.arrive_policy`` 唯一决定：

* ``自动收口``：末笔同事务把单收成「已收口」、设备回「空闲」，并写收口痕；
* ``只亮到站``：末笔只点亮到站（``arrived_at`` + 到站事件），单仍「在途」、
  设备仍「校时中」，直到人工点收口才终态，且只在此时写收口痕。

收口痕（``ticket_events.kind`` 为 ``到站自动收口`` 或 ``人工收口``）只在这两处
产生，只亮臂不得伪造。
"""
from __future__ import annotations

from app.services.common import now_iso

# 钟规口径二选一
POLICY_AUTO = "自动收口"
POLICY_LIT = "只亮到站"
POLICIES = (POLICY_AUTO, POLICY_LIT)

# 事件种类
EV_OPEN = "开单"
EV_ARRIVED = "到站"
EV_ARRIVAL_REVOKED = "到站撤销"
EV_AUTO_CLOSE = "到站自动收口"
EV_MANUAL_CLOSE = "人工收口"
EV_ROLLBACK = "失败回滚"

# 收口痕的唯二来源
CLOSE_TRACE_KINDS = (EV_AUTO_CLOSE, EV_MANUAL_CLOSE)

# 测试用故障注入开关：置 True 后下一次末笔终态处理抛错，
# 验证同事务半截回滚（脏态不得落库）。
_fail_next_arrival = False


def arm_failure(armed: bool = True) -> None:
    global _fail_next_arrival
    _fail_next_arrival = armed


def add_event(conn, ticket_id: int, kind: str, detail: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO ticket_events(ticket_id, kind, at, detail) VALUES (?,?,?,?)",
        (ticket_id, kind, now_iso(), detail or None),
    )
    return cur.lastrowid


def list_events(conn, ticket_id: int | None = None) -> list[dict]:
    if ticket_id is None:
        rows = conn.execute("SELECT * FROM ticket_events ORDER BY id DESC LIMIT 100").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM ticket_events WHERE ticket_id=? ORDER BY id", (ticket_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def has_close_trace(conn, ticket_id: int) -> bool:
    """收口痕复核：只认两种收口事件，到站事件不算。"""
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM ticket_events WHERE ticket_id=? AND kind IN (?,?)",
        (ticket_id, *CLOSE_TRACE_KINDS),
    ).fetchone()
    return row["c"] > 0


def is_arrived(ticket) -> bool:
    """到站的唯一读侧口径：在途且已落到站时刻。"""
    return ticket is not None and ticket["status"] == "在途" and ticket["arrived_at"] is not None


def finalize_on_arrival(conn, ticket_id: int) -> tuple[str, str] | None:
    """末笔 remain_ms=0 后的唯一分叉入口，必须与拧表写在同一事务里。

    返回 ``(口径, 动作)``；非在途单返回 None。
    """
    t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
    if t is None or t["status"] != "在途":
        return None
    rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
    policy = rules["arrive_policy"]
    ts = now_iso()

    # 两种口径都先落到站时刻与到站事件（只亮臂的到站徽章读这里）
    if t["arrived_at"] is None:
        conn.execute("UPDATE sync_tickets SET arrived_at=? WHERE id=?", (ts, ticket_id))
    add_event(conn, ticket_id, EV_ARRIVED, f"末笔 remain_ms=0 / 口径={policy}")

    # 故障注入点：模拟到站触发中途失败，整个事务回滚到拧末笔前
    if _fail_next_arrival:
        raise RuntimeError("注入故障：到站触发中途失败")

    if policy == POLICY_AUTO:
        # 自动收口口径：末笔 0 即终态，设备同事务回空闲，并写可核收口痕
        conn.execute(
            "UPDATE sync_tickets SET status=?, closed_at=? WHERE id=?",
            ("已收口", ts, ticket_id),
        )
        conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("空闲", t["device_id"]))
        add_event(conn, ticket_id, EV_AUTO_CLOSE, "末笔自动收口，设备回空闲")
        return policy, EV_AUTO_CLOSE

    # 只亮到站口径：终态不许自动变化，单仍在途、设备仍校时中，等人工收口
    return policy, EV_ARRIVED


def reconcile_device_arrivals(conn, device_id: int) -> None:
    """旁路改 local 后重算在途单到站标记。

    终态单（已收口/已回滚）一律不碰——自动收口单不得被改钟打回在途；
    只重算仍「在途」的单，保证到站色与设备钟读数同一口径。
    """
    d = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
    if d is None:
        return
    rows = conn.execute(
        "SELECT * FROM sync_tickets WHERE device_id=? AND status='在途' ORDER BY id",
        (device_id,),
    ).fetchall()
    for t in rows:
        on_target = d["local_ms"] == t["target_ms"]
        if on_target and t["arrived_at"] is None:
            conn.execute(
                "UPDATE sync_tickets SET arrived_at=? WHERE id=?", (now_iso(), t["id"])
            )
            add_event(conn, t["id"], EV_ARRIVED, "旁路改钟后重新对齐目标")
        elif not on_target and t["arrived_at"] is not None:
            conn.execute("UPDATE sync_tickets SET arrived_at=NULL WHERE id=?", (t["id"],))
            add_event(conn, t["id"], EV_ARRIVAL_REVOKED, "旁路改 local 后重新偏离目标")
