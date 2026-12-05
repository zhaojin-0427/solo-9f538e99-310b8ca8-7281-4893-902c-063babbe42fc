#!/usr/bin/env python3
"""题目要求的交付前场景核验：

场景一（可解）：旋律 M1 第 5 拍在 1 弦 2 品拨 F#4，截断伴奏 A1（1 弦空弦 E4，
第 1 拍起 8 拍的长音）。修前/修后都在撞弦拍（第 5 拍）核对“实际在响的音”，
并核对两条规则下的两项代价。

场景二（无解）：旋律与伴奏同在第 1 拍、同 6 弦 0 品低音 E，该音高 0–12 品内
只有 6 弦一个位置，缩短伴奏也无法消除同拍撞弦 -> 必须提示无解，且原谱分析/试听数据照用。

用法：python scripts/verify_demo.py [BASE_URL]
只使用标准库，可在任意 Python 3.10+ 环境运行。
"""
import json
import sys
import urllib.request
import urllib.error

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"

DEMO_TRUNCATE = {
    "bpm": 100,
    "notes": [
        {"id": "M1", "voice": "melody", "string": 1, "fret": 2, "start": 5, "duration": 2},
        {"id": "A1", "voice": "accomp", "string": 1, "fret": 0, "start": 1, "duration": 8},
    ],
}
DEMO_UNSAT = {
    "bpm": 100,
    "notes": [
        {"id": "M1", "voice": "melody", "string": 6, "fret": 0, "start": 1, "duration": 2},
        {"id": "A1", "voice": "accomp", "string": 6, "fret": 0, "start": 1, "duration": 1},
    ],
}

failures: list[str] = []
checks = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global checks
    checks += 1
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" —— {detail}" if detail else ""))
    if not cond:
        failures.append(f"{name}: {detail}")


def call(path: str, payload: dict, method: str = "POST") -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return json.loads(body)
        except Exception:
            raise RuntimeError(f"{path} HTTP {e.code}: {body[:300]}")


def get(path: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def beat_active(analysis: dict, beat: int) -> list[str]:
    return analysis["beats"][beat - 1]["active_ids"]


def main() -> int:
    print(f"== 目标服务：{BASE} ==")

    status, html = get("/api/health")
    check("健康检查 /api/health 200", status == 200 and '"ok":true' in html.replace(" ", ""), html[:120])
    status, page = get("/")
    check("首页 GET / 返回校谱页面", status == 200 and "六线谱截音诊断与修谱" in page,
          f"HTTP {status}, {len(page)} bytes")
    status, js = get("/static/app.js")
    check("前端脚本 /static/app.js 可访问", status == 200 and "AudioEngine" in js, f"HTTP {status}")
    status, css = get("/static/style.css")
    check("样式 /static/style.css 可访问", status == 200 and "beat-grid" in css, f"HTTP {status}")

    # ---------------- 场景一：旋律截断伴奏 ----------------
    print("\n-- 场景一：旋律 M1 截断伴奏 A1（撞弦拍 = 第 5 拍）--")
    ana = call("/api/analyze", DEMO_TRUNCATE)
    check("分析接口返回 ok", ana.get("ok") is True, str(ana.get("error", "")))
    a0 = ana["analysis"]
    na0 = a0["note_analysis"]
    print("  修前标注：")
    for nid in ("A1", "M1"):
        n = next(n for n in a0["notes"] if n["id"] == nid)
        r = na0[nid]
        print(f"    {nid} [{n['voice_cn']}] {n['string']}弦{n['fret']}品 {n['pitch']} "
              f"第{n['start']}拍起 {n['duration']}拍 -> 状态={r['status']} "
              f"实际{r['effective_duration']}拍" + (f"，被 {r['truncated_by']} 截断" if r["truncated_by"] else ""))
    check("修前 A1 被截短：8 拍 -> 实际 4 拍",
          na0["A1"]["status"] == "truncated" and na0["A1"]["effective_duration"] == 4,
          f"status={na0['A1']['status']}, eff={na0['A1']['effective_duration']}")
    check("修前截断者是第5拍的旋律 M1", na0["A1"]["truncated_by"] == "M1")
    before_beat5 = beat_active(a0, 5)
    print(f"  修前第 5 拍（撞弦拍）实际在响：{before_beat5}")
    check("修前撞弦拍第5拍只听到旋律 M1（A1 恰在该拍被截）",
          before_beat5 == ["M1"], str(before_beat5))
    check("修前第1拍在响的是长音 A1", beat_active(a0, 1) == ["A1"], str(beat_active(a0, 1)))

    # 规则 B：伴奏少响总拍数最少（本次主选规则）
    sol_b = call("/api/solve", {**DEMO_TRUNCATE, "rule": "beats"})
    check("规则B求解 ok", sol_b.get("ok") is True, str(sol_b.get("error", "")))
    sb = sol_b["selected"]
    check("规则B存在可行解", sb.get("feasible") is True, sb.get("reason", ""))
    cb = sb["costs"]
    print(f"  规则B「{sb['rule_cn']}」代价：改弦 {cb['changed_strings']} 个音，"
          f"伴奏少响 {cb['lost_beats']} 拍；引擎复核 clean={sb.get('verified_clean')}")
    for ch in sb.get("changes", []):
        print(f"    改动 {ch['id']} [{ch['voice_cn']}] {ch['pitch']}："
              f"{ch['string_from']}弦{ch['fret_from']}品 -> {ch['string_to']}弦{ch['fret_to']}品"
              + (f"；时值 {ch['duration_from']}->{ch['duration_to']}" if ch["shortened_beats"] else ""))
    check("规则B代价一：改弦音符数 = 1", cb["changed_strings"] == 1, str(cb))
    check("规则B代价二：伴奏少响总拍数 = 0", cb["lost_beats"] == 0, str(cb))
    check("规则B修后引擎复核全部响满", sb.get("verified_clean") is True)
    repaired_payload = {"bpm": DEMO_TRUNCATE["bpm"], "notes": sb["notes"]}
    ana_b = call("/api/analyze", repaired_payload)
    check("对新谱再次分析接口通过", ana_b.get("ok") is True, str(ana_b.get("error", "")))
    after_beat5 = beat_active(ana_b["analysis"], 5)
    print(f"  修后第 5 拍（同一撞弦拍）实际在响：{after_beat5}")
    check("修后撞弦拍第5拍 M1 与 A1 同时在响（改弦分开）",
          set(after_beat5) == {"M1", "A1"}, str(after_beat5))
    # 音高/起拍不变（用标准定弦 MIDI 表精确核对）
    open_midi = {1: 64, 2: 59, 3: 55, 4: 50, 5: 45, 6: 40}
    for n in sb["notes"]:
        om = next(x for x in DEMO_TRUNCATE["notes"] if x["id"] == n["id"])
        check(f"新谱 {n['id']} 起拍不变（{om['start']}）", n["start"] == om["start"])
        check(f"新谱 {n['id']} 音高不变（midi {open_midi[om['string']] + om['fret']}）",
              n["midi"] == open_midi[om["string"]] + om["fret"],
              f"new midi={n['midi']}")
        check(f"新谱 {n['id']} 品在 0..12", 0 <= n["fret"] <= 12)

    # 规则 A：改弦音符最少（对照规则）
    sol_a = call("/api/solve", {**DEMO_TRUNCATE, "rule": "strings"})
    sa = sol_a["selected"]
    ca = sa["costs"]
    print(f"  规则A「{sa['rule_cn']}」代价：改弦 {ca['changed_strings']} 个音，"
          f"伴奏少响 {ca['lost_beats']} 拍")
    a1_new = next(n for n in sa["notes"] if n["id"] == "A1")
    check("规则A代价一：改弦音符数 = 0（仅缩短伴奏）", ca["changed_strings"] == 0, str(ca))
    check("规则A代价二：伴奏少响总拍数 = 4（8->4）",
          ca["lost_beats"] == 4 and a1_new["duration"] == 4,
          f"costs={ca}, A1 duration={a1_new['duration']}")
    check("规则A修后复核干净", sa.get("verified_clean") is True)
    cmp = sol_b.get("comparison", {})
    check("响应附带两条规则对照代价",
          cmp.get("strings", {}).get("costs", {}).get("changed_strings") == 0 and
          cmp.get("beats", {}).get("costs", {}).get("lost_beats") == 0,
          json.dumps(cmp, ensure_ascii=False))

    # ---------------- 场景二：无解 ----------------
    print("\n-- 场景二：同弦同拍低音 E，无等价改弦位 -> 无解 --")
    ana2 = call("/api/analyze", DEMO_UNSAT)
    a2 = ana2["analysis"]
    print("  原谱分析：",
          {nid: (r["status"], r["effective_duration"]) for nid, r in a2["note_analysis"].items()})
    check("无解示例原谱分析照常：A1 未响、M1 正常",
          a2["note_analysis"]["A1"]["status"] == "silenced" and
          a2["note_analysis"]["M1"]["status"] == "ok")
    check("无解示例第1拍试听数据只有旋律 M1", beat_active(a2, 1) == ["M1"],
          str(beat_active(a2, 1)))
    sol2 = call("/api/solve", {**DEMO_UNSAT, "rule": "beats"})
    s2 = sol2["selected"]
    check("无解示例求解返回 feasible=false", sol2.get("ok") is True and s2.get("feasible") is False)
    print("  无解提示：\n    " + str(s2.get("reason", "")).replace("\n", "\n    "))
    reason2 = s2.get("reason", "")
    check("无解提示包含具体冲突与后续建议",
          "无解" in reason2 and "6" in reason2 and "放宽限制" in reason2,
          reason2[:200])
    sol2a = call("/api/solve", {**DEMO_UNSAT, "rule": "strings"})
    check("规则A同样判定无解", sol2a["selected"].get("feasible") is False)
    # 无解后原谱试听端点仍可用
    ana2b = call("/api/analyze", DEMO_UNSAT)
    check("无解后原谱分析/试听数据仍可正常返回",
          ana2b.get("ok") and ana2b["analysis"]["summary"]["silenced"] == 1)

    # ---------------- 非法输入 ----------------
    bad = call("/api/analyze", {"notes": [{"voice": "melody", "string": 1, "fret": 99,
                                           "start": 1, "duration": 1}]})
    check("非法品数返回中文错误", bad.get("ok") is False and "品" in bad.get("error", ""),
          bad.get("error", ""))

    print(f"\n== 核验完成：{checks - len(failures)}/{checks} 项通过 ==")
    if failures:
        print("失败项：")
        for f in failures:
            print("  - " + f)
        return 1
    print("ALL SCENARIO CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
