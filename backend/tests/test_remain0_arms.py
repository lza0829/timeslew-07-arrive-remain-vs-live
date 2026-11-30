"""脚本一：remain_ms=0 自动收口 / 只亮到站 两臂对照。

同一「末笔 remain=0」夹具下，两臂验收量相反：
- 自动收口径：末笔后单必须已收口、设备回空闲，且写出可核收口痕；
- 只亮口径：末笔后单必须仍在途、设备仍校时中，无收口痕，人工点收口才终态。
另覆盖：未拧完点收口（另题，不阻断终态语义）、重复末笔 409、
事件旁读终态与设备空闲灯同屏一致。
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

GAP = 3000  # 种子设备1本地慢 3200；开单前先把缺口摆成 3000，正好 6 笔拧完


def arm_auto_close():
    client, tmp, arrival = fresh_client()
    chk = Check("臂A 自动收口：末笔0即终态")
    # 摆夹具：把设备1的本地钟拨到 target 恰好差 3000
    set_gap(client, GAP)
    set_policy(client, arrival.POLICY_AUTO)

    t = open_slew(client)
    last = slew_to_zero(client, t["id"], GAP)
    chk.eq(last["到站口径"], arrival.POLICY_AUTO, "末笔响应带自动收口口径")
    chk.eq(last["到站动作"], arrival.EV_AUTO_CLOSE, "末笔动作=到站自动收口")
    chk.ok(last["已终态"], "末笔响应已终态=True")
    chk.ok(last["有收口痕"], "末笔响应带可核收口痕")

    # 走查：末笔写入后立刻读校时单状态机 + 设备同步态 + 收口钮可用性
    t2 = get_ticket(client, t["id"])
    d2 = get_device(client, 1)
    chk.eq(t2["status"], "已收口", "自动收口臂：单状态机=已收口")
    chk.ok(t2["closed_at"] is not None, "自动收口臂：closed_at 已写")
    chk.ok(t2["arrived_at"] is not None, "自动收口臂：到站时刻已写")
    chk.eq(d2["sync_state"], "空闲", "自动收口臂：设备同步态=空闲（空闲灯）")
    chk.eq(d2["local_ms"], t2["target_ms"], "设备钟已对齐目标")

    # 收口痕复核：只认 到站自动收口/人工收口，到站事件本身不算
    kinds = event_kinds(client, t["id"])
    chk.ok(arrival.EV_AUTO_CLOSE in kinds, "事件流含 到站自动收口 痕")
    chk.ok(arrival.EV_ARRIVED in kinds, "事件流含 到站 行")
    detail = client.get(f"/api/校时单/{t['id']}/事件").json()
    chk.ok(detail["有收口痕"], "事件旁读接口确认有收口痕")
    chk.ok(not detail["到站"], "已终态单不再被读成在途到站")

    # 同屏互证：对读屏里终态与设备空闲灯必须一致
    view = client.get("/api/对读").json()
    vt = next(x for x in view["校时单"] if x["id"] == t["id"])
    vd = next(x for x in view["设备"] if x["id"] == 1)
    chk.eq(vt["status"], "已收口", "对读屏：单=已收口")
    chk.eq(vd["sync_state"], "空闲", "对读屏：设备=空闲（同屏一致）")
    chk.ok(vt["有收口痕"], "对读屏：收口痕标记=True")

    # 终态后再拧被拒，不会冒出第二张痕
    r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})
    chk.eq(r.status_code, 409, "已终态单再拧→409")
    # 收口/回滚按钮在终态后同样失效
    chk.eq(client.post(f"/api/校时单/{t['id']}/收口").status_code, 409, "终态后收口钮不可用")
    chk.eq(client.post(f"/api/校时单/{t['id']}/失败回滚").status_code, 409, "终态后回滚钮不可用")
    tmp.cleanup()
    return chk.report()


def arm_light_only():
    client, tmp, arrival = fresh_client()
    chk = Check("臂B 只亮到站：末笔0仍在途，人工收口才终态")
    set_gap(client, GAP)
    set_policy(client, arrival.POLICY_LIT)

    t = open_slew(client)
    last = slew_to_zero(client, t["id"], GAP)
    chk.eq(last["到站口径"], arrival.POLICY_LIT, "末笔响应带只亮到站口径")
    chk.eq(last["到站动作"], arrival.EV_ARRIVED, "末笔动作=到站（非收口）")
    chk.ok(not last["已终态"], "末笔响应已终态=False")
    chk.ok(not last["有收口痕"], "只亮臂末笔无收口痕（不得伪造）")

    # 走查：末笔后状态机仍是在途、设备仍校时中、收口钮仍可点
    t2 = get_ticket(client, t["id"])
    d2 = get_device(client, 1)
    chk.eq(t2["status"], "在途", "只亮臂：单状态机仍=在途")
    chk.ok(t2["closed_at"] is None, "只亮臂：closed_at 仍为空")
    chk.ok(t2["arrived_at"] is not None, "只亮臂：到站时刻已点亮")
    chk.eq(d2["sync_state"], "校时中", "只亮臂：设备同步态仍=校时中")
    kinds = event_kinds(client, t["id"])
    chk.ok(arrival.EV_ARRIVED in kinds, "事件流含 到站 行")
    chk.ok(not any(k in (arrival.EV_AUTO_CLOSE, arrival.EV_MANUAL_CLOSE) for k in kinds),
           "只亮臂人工收口前无任何收口痕")
    detail = client.get(f"/api/校时单/{t['id']}/事件").json()
    chk.ok(detail["到站"], "事件旁读接口确认在途到站=True")
    chk.ok(not detail["有收口痕"], "事件旁读接口确认无收口痕")

    # 对读屏同屏：在途到站单 + 校时中
    view = client.get("/api/对读").json()
    vt = next(x for x in view["校时单"] if x["id"] == t["id"])
    vd = next(x for x in view["设备"] if x["id"] == 1)
    chk.eq(vt["status"], "在途", "对读屏：单仍在途")
    chk.ok(vt["到站"], "对读屏：到站标记=True（到站色可渲染）")
    chk.eq(vd["sync_state"], "校时中", "对读屏：设备仍校时中（同屏一致）")

    # 重复末笔被拒，不会重复点亮
    r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})
    chk.eq(r.status_code, 409, "remain=0 再拧→409（双人/重复末笔同一把锁）")

    # 人工收口前后各核一次空闲灯
    before = get_device(client, 1)
    chk.eq(before["sync_state"], "校时中", "人工收口前：空闲灯=校时中")
    r = client.post(f"/api/校时单/{t['id']}/收口")
    chk.eq(r.status_code, 200, "人工收口钮仍可点且收口成功")
    chk.ok(r.json()["有收口痕"], "人工收口后写出可核收口痕")
    t3 = get_ticket(client, t["id"])
    d3 = get_device(client, 1)
    chk.eq(t3["status"], "已收口", "人工收口后：单=已收口（此刻才终态）")
    chk.eq(d3["sync_state"], "空闲", "人工收口后：空闲灯同跳=空闲")
    kinds2 = event_kinds(client, t["id"])
    chk.ok(arrival.EV_MANUAL_CLOSE in kinds2, "事件流含 人工收口 痕")
    view2 = client.get("/api/对读").json()
    vd2 = next(x for x in view2["设备"] if x["id"] == 1)
    vt2 = next(x for x in view2["校时单"] if x["id"] == t["id"])
    chk.eq(vd2["sync_state"], "空闲", "对读屏收口后：设备=空闲")
    chk.eq(vt2["status"], "已收口", "对读屏收口后：单=已收口（同屏一致）")
    tmp.cleanup()
    return chk.report()


def close_before_arrival_is_separate_case():
    """未拧完就点收口：另题，但人工收口痕语义必须仍然成立。"""
    client, tmp, arrival = fresh_client()
    chk = Check("附：未到站先收口（另题，不污染终态口径）")
    set_policy(client, arrival.POLICY_LIT)
    t = open_slew(client)
    client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})  # 只拧一笔，未到站
    mid = get_ticket(client, t["id"])
    chk.eq(mid["status"], "在途", "未到站：仍在途")
    chk.ok(mid["arrived_at"] is None, "未到站：无到站时刻")
    r = client.post(f"/api/校时单/{t['id']}/收口")
    chk.eq(r.status_code, 200, "人工收口允许（另题）")
    kinds = event_kinds(client, t["id"])
    chk.ok(arrival.EV_MANUAL_CLOSE in kinds, "仍只写人工收口痕，不写到站痕")
    chk.ok(arrival.EV_ARRIVED not in kinds, "未到站不得伪造到站事件")
    chk.eq(get_device(client, 1)["sync_state"], "空闲", "收口后设备回空闲")
    tmp.cleanup()
    return chk.report()


if __name__ == "__main__":
    results = [arm_auto_close(), arm_light_only(), close_before_arrival_is_separate_case()]
    finish_or_exit(results)
