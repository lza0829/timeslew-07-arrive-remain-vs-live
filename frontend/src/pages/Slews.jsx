import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Slews() {
  const [rows, setRows] = useState([]);
  const [tickets, setTickets] = useState([]);
  const [tid, setTid] = useState(0);
  const [err, setErr] = useState("");
  const [last, setLast] = useState(null);
  const load = () =>
    Promise.all([api("/拧表"), api("/校时单")])
      .then(([a, b]) => {
        setRows(a);
        const open = b.filter((x) => x.status === "在途" && x.mode === "缓变");
        setTickets(open);
        if (open[0]) setTid(open[0].id);
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);

  const tick = () =>
    api(`/拧表/${tid}`, { method: "POST", body: JSON.stringify({ apply_ms: 500 }) })
      .then((r) => {
        setLast(r);
        return load();
      })
      .catch((e) => setErr(String(e.message || e)));

  return (
    <div>
      <h1>拧表轨</h1>
      <p className="muted">缓变模式：按剩余差值一点点拧。末笔 remain_ms=0 后按钟规口径分叉。</p>
      <div className="row" style={{ marginTop: "0.8rem" }}>
        <select value={tid} onChange={(e) => setTid(Number(e.target.value))}>
          {tickets.map((t) => (
            <option key={t.id} value={t.id}>
              单#{t.id}
              {t.arrived_at ? "（已到站）" : ""}
            </option>
          ))}
        </select>
        <button className="primary" disabled={!tid} onClick={tick}>
          拧 500ms
        </button>
      </div>

      {last && (
        <div className="card" style={{ marginTop: "0.8rem" }}>
          <div className="row">
            <span className="badge">口径 {last.到站口径 || "—"}</span>
            <span className="badge">动作 {last.到站动作 || "推进中"}</span>
            <span className={last.已终态 ? "badge ok" : "badge busy"}>
              {last.已终态 ? "已终态" : "仍在途"}
            </span>
            <span className={last.有收口痕 ? "badge ok" : "badge"}>
              {last.有收口痕 ? "有收口痕" : "无收口痕"}
            </span>
            <span className="badge">剩余 {last.拧表.remain_ms} ms</span>
            <span className="badge">设备 {last.设备.sync_state}</span>
          </div>
        </div>
      )}

      <table style={{ marginTop: "1rem" }}>
        <thead>
          <tr>
            <th>ID</th>
            <th>单</th>
            <th>速率ppm</th>
            <th>剩余ms</th>
            <th>结果</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.id}</td>
              <td>{r.ticket_id}</td>
              <td>{r.rate_ppm}</td>
              <td className={r.remain_ms === 0 ? "mono" : "mono"}>{r.remain_ms}</td>
              <td>{r.result}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {err && <div className="err">{err}</div>}
    </div>
  );
}
