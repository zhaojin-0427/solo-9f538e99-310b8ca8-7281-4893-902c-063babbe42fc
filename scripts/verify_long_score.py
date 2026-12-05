#!/usr/bin/env python3
"""本轮长谱修复的交付核验（对运行中的服务打真实 HTTP）：

场景一（重复撞弦长谱）：旋律、伴奏各填满 32 拍，每拍一个 1弦0品 E4、
  时值 1 拍。旧求解器在该谱面上会把 gunicorn 30s worker 时限耗到超时；
  本脚本要求两条规则都在时限内返回精确最优（改弦 32、少响 0 拍，
  同价顺序 -> 32 个旋律音移到 2弦5品，伴奏保留 1弦0品），且回包新谱
  经 /api/analyze 复核每个音都响满新时值、每拍两音同在响。
场景二（长音跨拍、多次同弦后拨）：A1 12 拍被第4拍 M1、第8拍 M2 先后
  后拨；只按最早一次（第4拍，间隔 3 拍）算缩短量 -> 规则A 少响 9 拍、
  A1 时值 12->3；规则B 改弦 1 个、少响 0 拍（A1 -> 2弦5品）。
场景三（末拍无解）：第 32 拍的 M32/A32 换成两个 6弦0品低音 E（该音高
  0–12 品内只有 6 弦一个位置）-> 两规则都必须快速判无解并给出具体原因；
  原谱 /api/analyze 照常（A32 撞弦未响、第32拍只响 M32）。

用法：python scripts/verify_long_score.py [BASE_URL]
只使用标准库，Python 3.10+。
"""
import json
import sys
import time
import urllib.request
import urllib.error

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
CLIENT_TIMEOUT = 30          # 与 Dockerfile/gunicorn --timeout 30 对齐
LIMIT_SECONDS = 28.0         # 留一点 HTTP/JSON 余量，必须在 worker 被杀前返回

failures: list[str] = []
checks = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global checks
    checks += 1
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" —— {detail}" if detail else ""))
    if not cond:
        failures.append(f"{name}: {detail}")


def call(path: str, payload: dict, timeout: float = CLIENT_TIMEOUT):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        status = e.code
    dt = time.perf_counter() - t0
    try:
        parsed = json.loads(body)
    except Exception:
        raise RuntimeError(f"{path} 非 JSON 响应 HTTP {status}: {body[:300]}")
    return status, parsed, dt


def fill_32(low_e_last_beat: bool = False) -> dict:
    notes = []
    for i in range(1, 33):
        s = 6 if (low_e_last_beat and i == 32) else 1
        notes.append({"id": f"M{i}", "voice": "melody", "string": s, "fret": 0,
                      "start": i, "duration": 1})
    for i in range(1, 33):
        s = 6 if (low_e_last_beat and i == 32) else 1
        notes.append({"id": f"A{i}", "voice": "accomp", "string": s, "fret": 0,
                      "start": i, "duration": 1})
    return {"bpm": 100, "notes": notes}


def beat_active(analysis: dict, beat: int) -> list[str]:
    return analysis["beats"][beat - 1]["active_ids"]


def main() -> int:
    print(f"== 长谱修复核验：{BASE} ==")

    # ---------------- 场景一：32 拍重复撞弦 ----------------
    print("\n-- 场景一：32 拍×两声部全为 1弦0品 E4 一拍音 --")
    big = fill_32(False)

    st, ana0, dt = call("/api/analyze", big)
    check("长谱分析 200 且 ok", st == 200 and ana0.get("ok") is True, f"HTTP {st}")
    a0 = ana0["analysis"]
    check("修前 32 个伴奏音全部撞弦未响", a0["summary"]["silenced"] == 32,
          str(a0["summary"]))
    check("修前每拍只响旋律 M_i",
          all(beat_active(a0, i) == [f"M{i}"] for i in range(1, 33)),
          f"beat1={beat_active(a0, 1)} beat32={beat_active(a0, 32)}")

    selected_by_rule = {}
    for rule in ("strings", "beats"):
        st, sol, dt = call("/api/solve", {**big, "rule": rule})
        check(f"[{rule}] /api/solve 在 {LIMIT_SECONDS:.0f}s 内返回（实际 {dt*1000:.0f}ms）",
              st == 200 and sol.get("ok") is True and dt < LIMIT_SECONDS,
              f"HTTP {st} dt={dt:.2f}s err={sol.get('error', '')}")
        sel = sol.get("selected", {})
        check(f"[{rule}] 所选结果 feasible=true", sel.get("feasible") is True,
              str(sel.get("reason", ""))[:200])
        check(f"[{rule}] verified_clean=true（引擎复核全响满）",
              sel.get("verified_clean") is True, str(sel.get("costs")))
        c = sel.get("costs", {})
        check(f"[{rule}] 精确最优代价：改弦 32、少响 0 拍",
              c.get("changed_strings") == 32 and c.get("lost_beats") == 0, str(c))
        rep = {n["id"]: n for n in sel.get("notes", [])}
        tie_ok = all((rep[f"A{i}"]["string"], rep[f"A{i}"]["fret"]) == (1, 0) and
                     (rep[f"M{i}"]["string"], rep[f"M{i}"]["fret"]) == (2, 5)
                     for i in range(1, 33))
        check(f"[{rule}] 同价音位顺序：A_i 留 1弦0品、M_i 移 2弦5品（E4 不变）",
              tie_ok,
              f"A1={ (rep.get('A1',{}).get('string'), rep.get('A1',{}).get('fret')) } "
              f"M1={ (rep.get('M1',{}).get('string'), rep.get('M1',{}).get('fret')) }")
        cmp = sol.get("comparison", {})
        other = "beats" if rule == "strings" else "strings"
        oc = cmp.get(other, {}).get("costs", {})
        check(f"[{rule}] 回包 comparison 含另一规则 [{other}] 的代价（32/0）",
              cmp.get(rule, {}).get("costs", {}).get("changed_strings") == 32 and
              oc.get("changed_strings") == 32 and oc.get("lost_beats") == 0,
              json.dumps(cmp, ensure_ascii=False)[:300])
        selected_by_rule[rule] = sel

        # 用回包新谱再打一次 /api/analyze，独立确认每个音响满新时值
        repaired_payload = {"bpm": big["bpm"], "notes": sel.get("notes")}
        st2, ana2, dt2 = call("/api/analyze", repaired_payload)
        check(f"[{rule}] 新谱再分析 200", st2 == 200 and ana2.get("ok") is True,
              f"HTTP {st2}")
        a2 = ana2.get("analysis", {})
        full = all(r["status"] == "ok" and
                   r["effective_duration"] == next(n["duration"] for n in sel["notes"]
                                                   if n["id"] == nid)
                   for nid, r in a2.get("note_analysis", {}).items())
        check(f"[{rule}] 新谱 64 个音全部 ok 且实际时值=新时值",
              a2.get("summary", {}).get("truncated") == 0 and
              a2.get("summary", {}).get("silenced") == 0 and full,
              str(a2.get("summary")))
        beats_ok = all(set(beat_active(a2, i)) == {f"M{i}", f"A{i}"}
                       for i in range(1, 33))
        check(f"[{rule}] 修后每拍 M_i/A_i 同在响（32 拍）", beats_ok,
              f"beat5={beat_active(a2, 5)}")

    # ---------------- 场景二：长音多次后拨，最早一次算缩短量 ----------------
    print("\n-- 场景二：A1 12 拍被第4拍 M1、第8拍 M2 多次同弦后拨 --")
    multi = {"bpm": 100, "notes": [
        {"id": "A1", "voice": "accomp", "string": 1, "fret": 0, "start": 1, "duration": 12},
        {"id": "M1", "voice": "melody", "string": 1, "fret": 2, "start": 4, "duration": 1},
        {"id": "M2", "voice": "melody", "string": 1, "fret": 5, "start": 8, "duration": 1},
    ]}
    st, ana, _ = call("/api/analyze", multi)
    na = ana["analysis"]["note_analysis"]["A1"]
    check("修前 A1 被最早的 M1（第4拍）截断为实际 3 拍",
          na["status"] == "truncated" and na["effective_duration"] == 3 and
          na["truncated_by"] == "M1", str(na))

    st, sol_a, dt = call("/api/solve", {**multi, "rule": "strings"})
    sa = sol_a["selected"]
    a1 = next(n for n in sa["notes"] if n["id"] == "A1")
    check("规则A：0 改弦、少响 9 拍（只按最早一次 12->3，而非两次之和 14）",
          sa["feasible"] and sa["costs"]["changed_strings"] == 0 and
          sa["costs"]["lost_beats"] == 9 and a1["duration"] == 3 and
          a1["string"] == 1 and a1["fret"] == 0 and sa["verified_clean"],
          f"costs={sa.get('costs')} A1={a1['duration']} dur dt={dt:.3f}s")

    st, sol_b, dt = call("/api/solve", {**multi, "rule": "beats"})
    sb = sol_b["selected"]
    a1b = next(n for n in sb["notes"] if n["id"] == "A1")
    a1b_pos = (a1b["string"], a1b["fret"], a1b["duration"])
    costs_b = sb.get("costs")
    check("规则B：少响 0 拍、改弦 1 个，A1 按顺序移到 2弦5品（E4 不变）",
          sb["feasible"] and sb["costs"]["lost_beats"] == 0 and
          sb["costs"]["changed_strings"] == 1 and
          a1b_pos == (2, 5, 12) and sb["verified_clean"],
          f"costs={costs_b} A1=(string,fret,duration)={a1b_pos}")

    # ---------------- 场景三：末拍两个 6弦0品低音 E -> 无解 ----------------
    print("\n-- 场景三：第32拍换成 M32/A32 两个 6弦0品 E2 --")
    last = fill_32(True)
    for rule in ("strings", "beats"):
        st, sol, dt = call("/api/solve", {**last, "rule": rule})
        sel = sol.get("selected", {})
        reason = sel.get("reason") or ""
        check(f"[{rule}] 末拍无解在 {LIMIT_SECONDS:.0f}s 内判明（{dt*1000:.0f}ms）",
              st == 200 and sol.get("ok") is True and sel.get("feasible") is False
              and dt < LIMIT_SECONDS, f"dt={dt:.2f}s")
        check(f"[{rule}] 无解原因定位第32拍 6 弦单音位并建议放宽限制",
              "第32拍" in reason and "6 弦" in reason and "放宽限制" in reason,
              reason.replace("\n", " ")[:160])
    st, ana_last, _ = call("/api/analyze", last)
    al = ana_last["analysis"]
    check("无解后原谱分析照常：A32 未响、M32 正常、第32拍在响集合=[M32]",
          ana_last.get("ok") and
          al["note_analysis"]["A32"]["status"] == "silenced" and
          al["note_analysis"]["M32"]["status"] == "ok" and
          beat_active(al, 32) == ["M32"],
          str({k: al["note_analysis"][k]["status"] for k in ("M32", "A32")}))

    print(f"\n== 长谱核验完成：{checks - len(failures)}/{checks} 项通过 ==")
    if failures:
        print("失败项：")
        for f in failures:
            print("  - " + f)
        return 1
    print("ALL LONG-SCORE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
