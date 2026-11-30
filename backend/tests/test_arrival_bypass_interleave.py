"""脚本二：末笔与旁路改钟交错 + 半截自动收回滚。

覆盖：
1. 末笔 remain=0 时到站触发中途注入故障 → 同事务整笔回滚到拧末笔前，
   脏态必须能从校时单状态机与设备同步态同时翻到（都回到拧前）；
2. 只亮口径末笔后旁路改 local：到站被撤销、单仍在途；人工收口前后状态机各核一次；
3. 自动收口口径收口后旁路改 local：终态单不得被改钟打回在途，收口痕仍在；
4. 只亮口径改钟后重新对齐：到站标记重算，状态机仍在途。
"""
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


def half_way_rollback():
    client, tmp, arrival = fresh_client()
    chk = Check("半截自动收：末笔事务中途失败 → 回到拧末笔前")
    set_gap(client, GAP)
    set_policy(client, arrival.POLICY_AUTO)
    t = open_slew(client)

    # 先拧到只剩最后 500ms（remain=500）
    target = t["target_ms"]
    last_gap_ticket = None
    while True:
        cur_t = get_ticket(client, t["id"])
        cur_d = get_device(client, 1)
        if cur_d["local_ms"] == target - 500:
            break
        r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})
        assert r.status_code == 200, r.text
        last_gap_ticket = r.json()

    before_local = get_device(client, 1)["local_ms"]
    before_ticket = get_ticket(client, t["id"])
    chk.eq(before_ticket["status"], "在途", "拧末笔前：单在途")
    chk.ok(before_ticket["arrived_at"] is None, "拧末笔前：无到站标记")
    chk.eq(get_device(client, 1)["sync_state"], "校时中", "拧末笔前：设备校时中")

    # 注入故障，拧末笔
    arrival.arm_failure(True)
    r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})
    arrival.arm_failure(False)
    chk.eq(r.status_code, 500, "故障注入后末笔请求返回 500")

    # 同事务回滚：设备钟、拧表行、状态机、同步态全部回到拧末笔前
    d_after = get_device(client, 1)
    t_after = get_ticket(client, t["id"])
    chk.eq(d_after["local_ms"], before_local, "回滚：设备 local_ms 回到拧末笔前")
    chk.eq(t_after["status"], "在途", "回滚：校时单状态机仍在途（脏态未落库）")
    chk.ok(t_after["arrived_at"] is None, "回滚：无半截到站标记")
    chk.eq(d_after["sync_state"], "校时中", "回滚：设备同步态仍校时中（与状态机同时翻到回滚）")
    slews = client.get("/api/拧表").json()
    chk.ok(all(s["remain_ms"] != 0 for s in slews if s["ticket_id"] == t["id"]),
           "回滚：没有 remain_ms=0 的脏拧表行")
    kinds = event_kinds(client, t["id"])
    chk.ok(arrival.EV_ARRIVED not in kinds, "回滚：无半截到站事件")
    chk.ok(arrival.EV_AUTO_CLOSE not in kinds, "回滚：无半截收口痕")

    # 故障解除后重拧末笔：正常自动收口，证明系统没被脏态卡死
    ok = slew_to_zero(client, t["id"], 500)
    chk.eq(ok["到站动作"], arrival.EV_AUTO_CLOSE, "故障解除后重拧末笔正常自动收口")
    chk.eq(get_ticket(client, t["id"])["status"], "已收口", "重拧后：单已收口")
    chk.eq(get_device(client, 1)["sync_state"], "空闲", "重拧后：设备空闲")
    tmp.cleanup()
    return chk.report()


def light_arm_clock_bypass():
    client, tmp, arrival = fresh_client()
    chk = Check("只亮臂：末笔后旁路改 local，到站撤销但终态不自动变")
    set_gap(client, GAP)
    set_policy(client, arrival.POLICY_LIT)
    t = open_slew(client)
    target = t["target_ms"]
    slew_to_zero(client, t["id"], GAP)

    arrived = get_ticket(client, t["id"])
    chk.ok(arrived["arrived_at"] is not None, "末笔后：已点亮到站")
    chk.eq(arrived["status"], "在途", "末笔后：仍在途")

    # 旁路改钟：本地钟偏开 500
    client.patch("/api/设备/1", json={"local_ms": target - 500})
    moved = get_ticket(client, t["id"])
    d_moved = get_device(client, 1)
    chk.ok(moved["arrived_at"] is None, "改钟后：到站标记撤销（到站色与设备钟同口径）")
    chk.eq(moved["status"], "在途", "改钟后：单仍在途，没有冒出终态")
    chk.eq(d_moved["sync_state"], "校时中", "改钟后：设备仍校时中")
    kinds = event_kinds(client, t["id"])
    chk.ok(arrival.EV_ARRIVAL_REVOKED in kinds, "事件流含 到站撤销 行")
    chk.ok(arrival.EV_MANUAL_CLOSE not in kinds, "改钟过程无伪造收口痕")

    # 旁路改回目标：到站重新点亮，仍在途
    client.patch("/api/设备/1", json={"local_ms": target})
    realigned = get_ticket(client, t["id"])
    chk.ok(realigned["arrived_at"] is not None, "重新对齐：到站再次点亮")
    chk.eq(realigned["status"], "在途", "重新对齐：仍在途等人工收口")

    # 人工收口前后状态机各核一次
    chk.eq(get_ticket(client, t["id"])["status"], "在途", "人工收口前：状态机在途")
    chk.eq(get_device(client, 1)["sync_state"], "校时中", "人工收口前：设备校时中")
    r = client.post(f"/api/校时单/{t['id']}/收口")
    chk.eq(r.status_code, 200, "人工收口成功")
    chk.eq(get_ticket(client, t["id"])["status"], "已收口", "人工收口后：状态机已收口")
    chk.eq(get_device(client, 1)["sync_state"], "空闲", "人工收口后：设备空闲")
    chk.ok(arrival.EV_MANUAL_CLOSE in event_kinds(client, t["id"]), "收口痕=人工收口")
    tmp.cleanup()
    return chk.report()


def auto_arm_clock_bypass_cannot_reopen():
    client, tmp, arrival = fresh_client()
    chk = Check("自动收口臂：收口后改钟不得打回在途")
    set_gap(client, GAP)
    set_policy(client, arrival.POLICY_AUTO)
    t = open_slew(client)
    target = t["target_ms"]
    slew_to_zero(client, t["id"], GAP)
    chk.eq(get_ticket(client, t["id"])["status"], "已收口", "前置：已自动收口")

    # 收口后旁路乱改本地钟
    client.patch("/api/设备/1", json={"local_ms": target - 1200})
    t2 = get_ticket(client, t["id"])
    d2 = get_device(client, 1)
    chk.eq(t2["status"], "已收口", "改钟后：单仍已收口，没被打回在途")
    chk.ok(t2["closed_at"] is not None, "改钟后：closed_at 保留")
    chk.ok(t2["arrived_at"] is not None, "改钟后：到站时刻保留")
    chk.eq(d2["sync_state"], "空闲", "改钟后：设备仍空闲")
    detail = client.get(f"/api/校时单/{t['id']}/事件").json()
    chk.ok(detail["有收口痕"], "改钟后：可核收口痕仍在")
    kinds = event_kinds(client, t["id"])
    chk.ok(arrival.EV_ARRIVAL_REVOKED not in kinds, "终态单不参与到站重算，无撤销事件")
    # 终态单对读屏依旧同屏一致
    view = client.get("/api/对读").json()
    vt = next(x for x in view["校时单"] if x["id"] == t["id"])
    vd = next(x for x in view["设备"] if x["id"] == 1)
    chk.eq(vt["status"], "已收口", "对读屏：终态保留")
    chk.eq(vd["sync_state"], "空闲", "对读屏：空闲灯保留")
    tmp.cleanup()
    return chk.report()


if __name__ == "__main__":
    results = [half_way_rollback(), light_arm_clock_bypass(), auto_arm_clock_bypass_cannot_reopen()]
    finish_or_exit(results)
