# 末笔 remain_ms=0 到站分叉验收

## 终态口径（只许一种，由 `clock_rules.arrive_policy` 唯一决定）

| 口径 | 末笔 remain=0 后的单状态机 | 设备同步态 | 收口痕 |
|---|---|---|---|
| `自动收口` | 同事务直接 `已收口`，写 `closed_at` | 同事务回 `空闲` | 写 `到站自动收口`（可核） |
| `只亮到站`（默认） | 仍 `在途`，只写 `arrived_at` | 仍 `校时中` | 无；人工点收口后才写 `人工收口` |

- 到站事件 `到站` 只点亮到站徽章，**不算收口痕**；收口痕只有
  `到站自动收口` / `人工收口` 两种，只在对应动作处产生，只亮臂不伪造。
- 终态单（已收口/已回滚）不参与旁路改钟重算：自动收口单改 local 不会被打回在途。
- 在途单旁路改 local 后重算到站标记：重新对齐→再点亮，偏离→写 `到站撤销`。
- 拧表/拨表写事务用 `BEGIN IMMEDIATE` 拿写锁，并发末笔一成一 409，痕不翻倍。
- 到站触发中途故障（测试注入）整笔回滚到拧末笔前，无半截脏态。

## 三个验收脚本（backend/ 下运行）

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt

.venv/bin/python tests/test_remain0_arms.py
.venv/bin/python tests/test_arrival_bypass_interleave.py
.venv/bin/python tests/test_concurrency_sideread_pairshot.py
```

1. `test_remain0_arms.py` — **remain0 自动收/只亮对照**：同一末笔夹具下两臂
   验收量相反；含末笔后状态机/同步态/收口钮互证、重复末笔 409、未到站先收口（另题）。
2. `test_arrival_bypass_interleave.py` — **末笔与旁路改钟交错半截脚本**：
   半截自动收回滚（状态机与同步态同时翻到回滚）、只亮臂改钟撤销/重亮、
   自动收口后改钟不得打回在途。
3. `test_concurrency_sideread_pairshot.py` — **并发 + 事件旁读同屏 + 对拍**：
   双人同时拧末步、对读屏终态与设备空闲灯同屏一致、两臂终态对拍（痕种类/时刻不同）。

脚本用 `_harness.fresh_client()`：app 单例，每用例独立临时库文件，互不串味。
