"""验收脚本公共夹具：每个用例一个独立临时库，跑完即弃。

运行方式（在 backend/ 下）：
    .venv/bin/python tests/_harness.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 让脚本可从 backend/ 直接运行，也可从 tests/ 运行
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# 固定一个根目录：app/config 只导入一次，每个用例一个独立 db 文件。
# 不做模块剔除——TestClient 的 portal 线程会长期持有首次导入的路由闭包，
# 反复 reload 反而让请求打到旧 DB_PATH。
_ROOT = tempfile.mkdtemp(prefix="timeslew-cases-")
_CASE_SEQ = 0
_APP_READY = False


def fresh_client():
    """返回指向全新独立库的 TestClient；app 单例，库每用例一个文件。"""
    global _CASE_SEQ, _APP_READY
    _CASE_SEQ += 1
    db_path = Path(_ROOT) / f"case-{_CASE_SEQ}.db"
    os.environ["TIMESLEW_DB"] = str(db_path)
    from fastapi.testclient import TestClient

    if not _APP_READY:
        from app.main import app
        from app.services import arrival as _arrival

        fresh_client._app = app
        fresh_client._arrival = _arrival
        _APP_READY = True
    arrival = fresh_client._arrival
    # 故障注入复位，避免跨用例串味
    arrival.arm_failure(False)
    client = TestClient(fresh_client._app, raise_server_exceptions=False)

    class _Handle:
        def cleanup(self):
            # 连接仍在 WAL 模式下打开，删文件会被 SQLite 重建；
            # 用例间靠唯一文件名天然隔离，这里只复位故障注入即可。
            arrival.arm_failure(False)

    # 新库建表 + 种子数据（幂等），随后健康检查确认就绪
    from app.seed import seed_if_empty

    seed_if_empty()
    client.get("/api/健康")
    return client, _Handle(), arrival


class Check:
    def __init__(self, title: str):
        self.title = title
        self.n = 0
        self.fails = []

    def ok(self, cond: bool, label: str):
        self.n += 1
        if cond:
            print(f"  ✓ {label}")
        else:
            self.fails.append(label)
            print(f"  ✗ 断言失败: {label}")

    def eq(self, got, want, label: str):
        self.ok(got == want, f"{label}（got={got!r} want={want!r}）")

    def report(self) -> bool:
        print(f"[{self.title}] {self.n} 条断言，失败 {len(self.fails)} 条")
        return not self.fails


def set_policy(client, policy: str):
    r = client.patch("/api/钟规", json={"arrive_policy": policy})
    assert r.status_code == 200, r.text
    assert r.json()["arrive_policy"] == policy


def set_gap(client, gap_ms: int, source_id: int = 1):
    """开单前把源钟偏移摆成缺口：开单时 target=local+offset，缺口即 offset。"""
    r = client.patch(f"/api/源钟/{source_id}", json={"offset_ms": gap_ms})
    assert r.status_code == 200, r.text


def open_slew(client, device_id=1, source_id=1):
    r = client.post("/api/校时单", json={"device_id": device_id, "source_id": source_id, "mode": "缓变"})
    assert r.status_code == 200, r.text
    return r.json()


def slew_to_zero(client, ticket_id: int, gap_ms: int):
    """按 500ms 一笔拧到 remain_ms=0，返回最后一笔响应。"""
    ticks = (abs(gap_ms) + 499) // 500
    last = None
    for _ in range(ticks):
        r = client.post(f"/api/拧表/{ticket_id}", json={"apply_ms": 500})
        assert r.status_code == 200, r.text
        last = r.json()
    assert last["拧表"]["remain_ms"] == 0
    return last


def get_ticket(client, ticket_id: int):
    rows = client.get("/api/校时单").json()
    return next(t for t in rows if t["id"] == ticket_id)


def get_device(client, device_id: int):
    return client.get(f"/api/设备/{device_id}").json()


def event_kinds(client, ticket_id: int):
    return [e["kind"] for e in client.get(f"/api/校时单/{ticket_id}/事件").json()["事件"]]


def finish_or_exit(reports: list[bool]):
    if all(reports):
        print(f"\n全部通过：{sum(reports)}/{len(reports)} 组")
        sys.exit(0)
    print("\n存在失败断言，退出码 1")
    sys.exit(1)
