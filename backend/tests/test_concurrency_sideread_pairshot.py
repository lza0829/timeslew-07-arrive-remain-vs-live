"""脚本三：双人同时拧末步、事件旁读终态同屏、自动收 vs 只亮再收对拍。

1. 并发：两个线程同时拧最后一笔，BEGIN IMMEDIATE 写锁下只许一个成功，
   另一个 409；到站行/收口痕不得翻倍。
2. 事件旁读：对读屏同一份响应里，终态口径与设备空闲灯必须同屏一致。
3. 对拍：同一 remain=0 夹具，自动收口径的收口后状态，与只亮口径人工收口后的
   状态对拍——终态同为「已收口+空闲+有收口痕」，区别只在收口痕种类与收口时刻。
"""
import threading

from _harness import (
    Check,
    event_kinds,
    finish_or_exit,
    fresh_client,
    get_device,
    get_ticket,
    open_slew,
    set_gap,
    set_policy,
    slew_to_zero,
)

GAP = 3000


def _pre_tick_to_last(client, ticket_id: int, target_ms: int):
    while get_device(client, 1)["local_ms"] != target_ms - 500:
        r = client.post(f"/api/拧表/{ticket_id}", json={"apply_ms": 500})
        assert r.status_code == 200, r.text


def concurrent_final_tick(policy: str):
    client, tmp, arrival = fresh_client()
    chk = Check(f"双人同时拧末步（{policy}）：一成一拒，痕不翻倍")
    set_gap(client, GAP)
    set_policy(client, policy)
    t = open_slew(client)
    _pre_tick_to_last(client, t["id"], t["target_ms"])

    results = []

    def worker():
        r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})
        results.append(r.status_code)

    th1 = threading.Thread(target=worker)
    th2 = threading.Thread(target=worker)
    th1.start(); th2.start(); th1.join(); th2.join()

    chk.eq(sorted(results), [200, 409], "并发末笔：一个 200 一个 409，没有双写")
    slews = [s for s in client.get("/api/拧表").json() if s["ticket_id"] == t["id"]]
    zero_rows = [s for s in slews if s["remain_ms"] == 0]
    chk.eq(len(zero_rows), 1, "remain_ms=0 的拧表行恰好一笔")
    kinds = event_kinds(client, t["id"])
    chk.eq(kinds.count(arrival.EV_ARRIVED), 1, "到站事件恰好一行")

    if policy == arrival.POLICY_AUTO:
        chk.eq(get_ticket(client, t["id"])["status"], "已收口", "自动收口臂：单已收口")
        chk.eq(get_device(client, 1)["sync_state"], "空闲", "自动收口臂：设备空闲")
        chk.eq(kinds.count(arrival.EV_AUTO_CLOSE), 1, "自动收口痕恰好一行")
    else:
        chk.eq(get_ticket(client, t["id"])["status"], "在途", "只亮臂：单仍在途")
        chk.eq(get_device(client, 1)["sync_state"], "校时中", "只亮臂：设备仍校时中")
        chk.ok(not any(k in arrival.CLOSE_TRACE_KINDS for k in kinds), "只亮臂：无收口痕")
        # 失败者之后人工收口仍可正常完成
        r = client.post(f"/api/校时单/{t['id']}/收口")
        chk.eq(r.status_code, 200, "只亮臂并发后人工收口仍成功")
        chk.eq(get_device(client, 1)["sync_state"], "空闲", "人工收口后空闲灯跳转")
    tmp.cleanup()
    return chk.report()


def side_read_same_screen():
    chk = Check("事件旁读：终态与设备空闲灯同屏一致（两臂各一次）")
    for policy, expect_status, expect_state in (
        ("自动收口", "已收口", "空闲"),
        ("只亮到站", "在途", "校时中"),
    ):
        # 每臂独立库，避免设备已有终态单导致开单/缺口夹具互相干扰
        client, tmp, arrival = fresh_client()
        set_gap(client, GAP)
        set_policy(client, policy)
        t = open_slew(client)
        slew_to_zero(client, t["id"], GAP)

        view = client.get("/api/对读").json()
        vt = next(x for x in view["校时单"] if x["id"] == t["id"])
        vd = next(x for x in view["设备"] if x["id"] == 1)
        ev = [e for e in view["单事件"] if e["ticket_id"] == t["id"]]
        ev_kinds = [e["kind"] for e in ev]
        chk.eq(vt["status"], expect_status, f"[{policy}] 对读屏单状态={expect_status}")
        chk.eq(vd["sync_state"], expect_state, f"[{policy}] 对读屏设备灯={expect_state}")
        chk.ok(arrival.EV_ARRIVED in ev_kinds, f"[{policy}] 同屏事件流含到站行")
        if policy == arrival.POLICY_AUTO:
            chk.ok(vt["有收口痕"], "[自动收口] 同屏收口痕=True")
            chk.ok(arrival.EV_AUTO_CLOSE in ev_kinds, "[自动收口] 同屏事件流含收口痕")
        else:
            chk.ok(vt["到站"], "[只亮到站] 同屏到站标记=True")
            chk.ok(not vt["有收口痕"], "[只亮到站] 同屏收口痕=False（未伪造）")
        # 单事件接口与对读屏口径一致
        detail = client.get(f"/api/校时单/{t['id']}/事件").json()
        chk.eq(detail["有收口痕"], vt["有收口痕"], f"[{policy}] 两读侧收口痕口径一致")
        chk.eq(detail["到站"], vt["到站"], f"[{policy}] 两读侧到站口径一致")
        tmp.cleanup()
    return chk.report()


def pair_shot_two_arms():
    """对拍：自动收后的状态 vs 只亮后人工收口的状态。"""
    # 臂A：自动收口
    c1, tmp1, arrival = fresh_client()
    set_gap(c1, GAP)
    set_policy(c1, arrival.POLICY_AUTO)
    ta = open_slew(c1)
    slew_to_zero(c1, ta["id"], GAP)
    snap_a = {
        "ticket": get_ticket(c1, ta["id"]),
        "device": get_device(c1, 1),
        "kinds": event_kinds(c1, ta["id"]),
    }

    # 臂B：只亮到站，再人工收口（独立新库同夹具）
    c2, tmp2, _ = fresh_client()
    set_gap(c2, GAP)
    set_policy(c2, arrival.POLICY_LIT)
    tb = open_slew(c2)
    slew_to_zero(c2, tb["id"], GAP)
    mid_b = get_ticket(c2, tb["id"])
    assert mid_b["status"] == "在途" and mid_b["arrived_at"] is not None
    c2.post(f"/api/校时单/{tb['id']}/收口")
    snap_b = {
        "ticket": get_ticket(c2, tb["id"]),
        "device": get_device(c2, 1),
        "kinds": event_kinds(c2, tb["id"]),
    }

    chk = Check("对拍：两臂终态同为已收口+空闲+有痕，痕种类与时刻不同")
    chk.eq(snap_a["ticket"]["status"], "已收口", "臂A 终态=已收口")
    chk.eq(snap_b["ticket"]["status"], "已收口", "臂B 终态=已收口")
    chk.eq(snap_a["device"]["sync_state"], "空闲", "臂A 设备=空闲")
    chk.eq(snap_b["device"]["sync_state"], "空闲", "臂B 设备=空闲")
    chk.eq(snap_a["device"]["local_ms"], snap_a["ticket"]["target_ms"], "臂A 钟对齐目标")
    chk.eq(snap_b["device"]["local_ms"], snap_b["ticket"]["target_ms"], "臂B 钟对齐目标")
    chk.ok(arrival.EV_AUTO_CLOSE in snap_a["kinds"], "臂A 痕=到站自动收口")
    chk.ok(arrival.EV_MANUAL_CLOSE in snap_b["kinds"], "臂B 痕=人工收口")
    chk.ok(arrival.EV_AUTO_CLOSE not in snap_b["kinds"], "臂B 无自动收口痕（不伪造）")
    # 自动收口：到站即收口，两个时刻相同；只亮再人工收：收口晚于到站
    chk.eq(snap_a["ticket"]["closed_at"], snap_a["ticket"]["arrived_at"], "臂A 收口时刻=到站时刻")
    chk.ok(snap_b["ticket"]["closed_at"] >= snap_b["ticket"]["arrived_at"], "臂B 收口时刻不早于到站")
    tmp1.cleanup(); tmp2.cleanup()
    return chk.report()


if __name__ == "__main__":
    results = [
        concurrent_final_tick("自动收口"),
        concurrent_final_tick("只亮到站"),
        side_read_same_screen(),
        pair_shot_two_arms(),
    ]
    finish_or_exit(results)
