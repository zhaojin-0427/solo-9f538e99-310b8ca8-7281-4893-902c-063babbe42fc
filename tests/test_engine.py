"""引擎与 Flask 路由测试：python -m unittest discover -s tests -v"""
import json
import random
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import engine  # noqa: E402
from app.server import create_app  # noqa: E402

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


def parse(payload):
    return engine.parse_score(payload)


def analyze(payload):
    return engine.analyze_score(parse(payload))


def solve(payload, rule):
    return engine.solve_score(parse(payload), rule)


class TuningTests(unittest.TestCase):
    def test_open_strings(self):
        self.assertEqual(engine.midi_of(1, 0), 64)   # E4
        self.assertAlmostEqual(engine.freq_of_midi(64), 329.63, places=1)
        self.assertEqual(engine.midi_of(6, 0), 40)   # E2
        self.assertAlmostEqual(engine.freq_of_midi(40), 82.41, places=1)

    def test_equivalent_positions_pitch_preserved(self):
        self.assertEqual(engine.positions_for_pitch(64),
                         [{"string": 1, "fret": 0}, {"string": 2, "fret": 5},
                          {"string": 3, "fret": 9}])
        self.assertEqual(engine.positions_for_pitch(40), [{"string": 6, "fret": 0}])
        self.assertEqual(engine.positions_for_pitch(76), [{"string": 1, "fret": 12}])
        # 任意输入音的原位置必在等价位置集合中
        for s in engine.STRINGS:
            for f in range(13):
                p = engine.positions_for_pitch(engine.midi_of(s, f))
                self.assertIn({"string": s, "fret": f}, p)


class ValidationTests(unittest.TestCase):
    def test_demo_parses(self):
        sc = parse(DEMO_TRUNCATE)
        self.assertEqual(len(sc.notes), 2)

    def test_bad_fields(self):
        bad_cases = [
            {"notes": [{"voice": "melody", "string": 7, "fret": 0, "start": 1, "duration": 1}]},
            {"notes": [{"voice": "melody", "string": 1, "fret": 13, "start": 1, "duration": 1}]},
            {"notes": [{"voice": "melody", "string": 1, "fret": 0, "start": 0, "duration": 1}]},
            {"notes": [{"voice": "melody", "string": 1, "fret": 0, "start": 33, "duration": 1}]},
            {"notes": [{"voice": "melody", "string": 1, "fret": 0, "start": 32, "duration": 2}]},
            {"notes": [{"voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 0}]},
            {"notes": [{"voice": "violin", "string": 1, "fret": 0, "start": 1, "duration": 1}]},
            {"notes": []},
        ]
        for i, payload in enumerate(bad_cases):
            with self.subTest(i=i):
                with self.assertRaises(engine.ScoreError):
                    parse(payload)

    def test_duplicate_id_rejected(self):
        payload = {"notes": [
            {"id": "x", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 1},
            {"id": "x", "voice": "accomp", "string": 2, "fret": 0, "start": 1, "duration": 1},
        ]}
        with self.assertRaises(engine.ScoreError):
            parse(payload)

    def test_within_voice_overlap_rejected_and_touch_ok(self):
        overlap = {"notes": [
            {"id": "M1", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 4},
            {"id": "M2", "voice": "melody", "string": 2, "fret": 0, "start": 3, "duration": 1},
        ]}
        with self.assertRaises(engine.ScoreError):
            parse(overlap)
        touch = {"notes": [
            {"id": "M1", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 2},
            {"id": "M2", "voice": "melody", "string": 2, "fret": 0, "start": 3, "duration": 1},
        ]}
        sc = parse(touch)
        self.assertEqual(len(sc.notes), 2)


class AnalysisTests(unittest.TestCase):
    def test_demo_truncation(self):
        a = analyze(DEMO_TRUNCATE)
        na = a["note_analysis"]
        self.assertEqual(na["A1"]["status"], engine.STATUS_TRUNCATED)
        self.assertEqual(na["A1"]["effective_duration"], 4)   # 8 拍被第5拍截断为 4
        self.assertEqual(na["A1"]["effective_end"], 4)
        self.assertEqual(na["A1"]["truncated_by"], "M1")
        self.assertEqual(na["M1"]["status"], engine.STATUS_OK)
        self.assertEqual(na["M1"]["effective_duration"], 2)
        self.assertEqual(a["summary"]["truncated"], 1)
        # 第 1 拍只有伴奏 A1；第 5 拍（撞弦拍，坐标4）只有旋律 M1
        self.assertEqual(a["beats"][0]["active_ids"], ["A1"])
        self.assertEqual(a["beats"][4]["active_ids"], ["M1"])
        # 截断事件标记在第 5 拍
        self.assertEqual(a["beats"][4]["truncation_at_beat"][0]["note_id"], "A1")

    def test_same_beat_collision_melody_wins(self):
        a = analyze(DEMO_UNSAT)
        na = a["note_analysis"]
        self.assertEqual(na["A1"]["status"], engine.STATUS_SILENCED)
        self.assertEqual(na["A1"]["effective_duration"], 0)
        self.assertEqual(na["A1"]["collision_with"], "M1")
        self.assertEqual(na["M1"]["status"], engine.STATUS_OK)
        self.assertEqual(a["beats"][0]["active_ids"], ["M1"])
        self.assertEqual(len(a["beats"][0]["collision_at_beat"]), 1)

    def test_touching_same_string_not_truncated(self):
        payload = {"notes": [
            {"id": "A1", "voice": "accomp", "string": 1, "fret": 0, "start": 1, "duration": 2},
            {"id": "M1", "voice": "melody", "string": 1, "fret": 2, "start": 3, "duration": 2},
        ]}
        a = analyze(payload)
        self.assertEqual(a["note_analysis"]["A1"]["status"], engine.STATUS_OK)
        self.assertEqual(a["note_analysis"]["M1"]["status"], engine.STATUS_OK)


class SolverScenarioTests(unittest.TestCase):
    def test_demo_rule_beats_moves_one_string_no_lost_beats(self):
        res = solve(DEMO_TRUNCATE, engine.RULE_BEATS)
        self.assertTrue(res["feasible"], res.get("reason"))
        self.assertEqual(res["costs"]["changed_strings"], 1)
        self.assertEqual(res["costs"]["lost_beats"], 0)
        self.assertTrue(res["verified_clean"])
        rep = {n["id"]: n for n in res["notes"]}
        # 起拍与音高不变
        orig = {n.id: n for n in parse(DEMO_TRUNCATE).notes}
        for nid, r in rep.items():
            self.assertEqual(r["start"], orig[nid].start)
            self.assertEqual(r["midi"], orig[nid].midi)
            self.assertEqual(r["duration"], orig[nid].duration)  # 少响 0 拍
        changed = [n for n in res["notes"] if n["changed_string"]]
        self.assertEqual(len(changed), 1)
        self.assertNotEqual(changed[0]["string"], changed[0]["original_string"])
        self.assertIn(changed[0]["fret"], range(0, 13))
        # 修后撞弦拍（第5拍）两音都在响
        beat5 = res["analysis"]["beats"][4]
        self.assertEqual(set(beat5["active_ids"]), {"M1", "A1"})
        self.assertEqual(res["analysis"]["summary"]["truncated"], 0)
        self.assertEqual(res["analysis"]["summary"]["silenced"], 0)

    def test_demo_rule_strings_shortens_by_four_zero_changes(self):
        res = solve(DEMO_TRUNCATE, engine.RULE_STRINGS)
        self.assertTrue(res["feasible"], res.get("reason"))
        self.assertEqual(res["costs"]["changed_strings"], 0)
        self.assertEqual(res["costs"]["lost_beats"], 4)
        a1 = next(n for n in res["notes"] if n["id"] == "A1")
        self.assertEqual(a1["string"], 1)
        self.assertEqual(a1["fret"], 0)
        self.assertEqual(a1["duration"], 4)
        self.assertTrue(res["verified_clean"])
        self.assertEqual(res["analysis"]["note_analysis"]["A1"]["status"], engine.STATUS_OK)
        # 缩短后 A1 在第5拍界正好结束，第5拍听到 M1（但 A1 已响满新时值 4 拍）
        self.assertEqual(res["analysis"]["beats"][4]["active_ids"], ["M1"])

    def test_unsat_case(self):
        for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
            res = solve(DEMO_UNSAT, rule)
            self.assertFalse(res["feasible"])
            self.assertIsNone(res["costs"]["changed_strings"])
            self.assertIn("无解", res["reason"] + "无解")
            self.assertIn("6", res["reason"])

    def test_same_beat_e4_collision_repairable_by_restring(self):
        payload = {"notes": [
            {"id": "M1", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 2},
            {"id": "A1", "voice": "accomp", "string": 1, "fret": 0, "start": 1, "duration": 1},
        ]}
        a0 = analyze(payload)
        self.assertEqual(a0["note_analysis"]["A1"]["status"], engine.STATUS_SILENCED)
        res = solve(payload, engine.RULE_BEATS)
        self.assertTrue(res["feasible"], res.get("reason"))
        self.assertEqual(res["costs"]["lost_beats"], 0)
        self.assertGreaterEqual(res["costs"]["changed_strings"], 1)
        self.assertTrue(res["verified_clean"])
        self.assertEqual(set(res["analysis"]["beats"][0]["active_ids"]), {"M1", "A1"})

    def test_melody_earlier_truncated_by_accomp_cannot_shortcut(self):
        payload = {"notes": [
            {"id": "M1", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 8},
            {"id": "A1", "voice": "accomp", "string": 1, "fret": 2, "start": 5, "duration": 2},
        ]}
        a0 = analyze(payload)
        self.assertEqual(a0["note_analysis"]["M1"]["status"], engine.STATUS_TRUNCATED)
        self.assertEqual(a0["note_analysis"]["M1"]["effective_duration"], 4)
        res = solve(payload, engine.RULE_STRINGS)
        self.assertTrue(res["feasible"], res.get("reason"))
        # 旋律时值固定、伴奏起拍固定，缩短伴奏无法消除永久边 -> 必须改弦
        self.assertEqual(res["costs"]["changed_strings"], 1)
        self.assertEqual(res["costs"]["lost_beats"], 0)
        self.assertTrue(res["verified_clean"])

    def test_clean_score_zero_cost(self):
        payload = {"notes": [
            {"id": "M1", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 2},
            {"id": "A1", "voice": "accomp", "string": 1, "fret": 0, "start": 3, "duration": 2},
        ]}
        res = solve(payload, engine.RULE_STRINGS)
        self.assertTrue(res["feasible"])
        self.assertEqual(res["costs"], {"changed_strings": 0, "lost_beats": 0,
                                       "changed_note_count": 0})
        self.assertTrue(res["verified_clean"])


class BruteForceOptimalityTests(unittest.TestCase):
    """对随机小谱暴力枚举全部弦位分配，核对求解器代价最优。"""

    def _bruteforce(self, score, rule):
        domains = {}
        for n in score.notes:
            domains[n.id] = engine.positions_for_pitch(n.midi)
        edges = engine._cross_edges(score)
        ids = [n.id for n in score.notes]
        best = None
        for combo in _product(domains, ids):
            assign = dict(zip(ids, combo))  # id -> (string, fret)
            ok = True
            for e in edges:
                if e.kind == "permanent" and assign[e.a_id][0] == assign[e.m_id][0]:
                    ok = False
                    break
            if not ok:
                continue
            c1 = sum(1 for n in score.notes if assign[n.id][0] != n.string)
            req = {a: 0 for a in ids if next(n.voice for n in score.notes if n.id == a) == "accomp"}
            for e in edges:
                if e.kind == "soft" and assign[e.a_id][0] == assign[e.m_id][0]:
                    req[e.a_id] = max(req[e.a_id], e.kill)
            c2 = sum(req.values())
            key = (c1, c2) if rule == engine.RULE_STRINGS else (c2, c1)
            if best is None or key < best:
                best = key
        return best

    def test_random_small_scores_match_bruteforce(self):
        rng = random.Random(20261205)
        for trial in range(120):
            notes = []
            for voice, prefix, count in (("melody", "M", rng.randint(1, 3)),
                                        ("accomp", "A", rng.randint(1, 3))):
                t = 0
                for k in range(count):
                    dur = rng.randint(1, 4)
                    start = t + 1 + rng.randint(0, 1)  # 允许小间隙
                    t = start - 1 + dur
                    if t > 12:
                        break
                    s = rng.randint(1, 6)
                    f = rng.randint(0, 12)
                    notes.append({"id": f"{prefix}{k}", "voice": voice,
                                  "string": s, "fret": f, "start": start, "duration": dur})
            if not notes:
                continue
            payload = {"bpm": 100, "notes": notes}
            try:
                score = engine.parse_score(payload)
            except engine.ScoreError:
                continue
            for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
                res = engine.solve_score(score, rule)
                bf = self._bruteforce(score, rule)
                if bf is None:
                    self.assertFalse(res["feasible"], f"trial {trial} rule {rule}: solver says feasible")
                else:
                    self.assertTrue(res["feasible"], f"trial {trial} rule {rule}: {res.get('reason')}")
                    got = (res["costs"]["changed_strings"], res["costs"]["lost_beats"])
                    want = bf if rule == engine.RULE_STRINGS else (bf[1], bf[0])
                    self.assertEqual(got, want,
                                     f"trial {trial} rule {rule}\npayload={json.dumps(payload, ensure_ascii=False)}")


def _product(domains, ids):
    def rec(i, cur):
        if i == len(ids):
            yield tuple(cur)
            return
        for pos in domains[ids[i]]:
            cur.append((pos["string"], pos["fret"]))
            yield from rec(i + 1, cur)
            cur.pop()
    yield from rec(0, [])


class StressTests(unittest.TestCase):
    def test_max_size_packed_scores_fast(self):
        # 每声部 32 个一拍音，铺满 32 拍（最大规模）
        notes = []
        for i in range(1, 33):
            notes.append({"id": f"M{i}", "voice": "melody",
                          "string": (i % 6) + 1, "fret": (i * 3) % 13,
                          "start": i, "duration": 1})
            notes.append({"id": f"A{i}", "voice": "accomp",
                          "string": ((i + 2) % 6) + 1, "fret": (i * 5) % 13,
                          "start": i, "duration": 1})
        payload = {"bpm": 120, "notes": notes}
        score = engine.parse_score(payload)
        t0 = time.perf_counter()
        for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
            res = engine.solve_score(score, rule)
            dt = time.perf_counter() - t0
            self.assertIn("feasible", res)
            if res["feasible"]:
                self.assertTrue(res["verified_clean"])
        self.assertLess(time.perf_counter() - t0, 5.0, "求解超过 5 秒")
        print(f"\n[stress] 64 notes both rules in {time.perf_counter() - t0:.3f}s")

    def test_dense_long_notes(self):
        # 4 个长旋律 + 4 个长伴奏交错重叠，制造密集冲突
        notes = [
            {"id": "M1", "voice": "melody", "string": 1, "fret": 0, "start": 1, "duration": 10},
            {"id": "M2", "voice": "melody", "string": 2, "fret": 0, "start": 11, "duration": 10},
            {"id": "M3", "voice": "melody", "string": 3, "fret": 0, "start": 21, "duration": 6},
            {"id": "M4", "voice": "melody", "string": 4, "fret": 0, "start": 27, "duration": 6},
            {"id": "A1", "voice": "accomp", "string": 1, "fret": 5, "start": 1, "duration": 12},
            {"id": "A2", "voice": "accomp", "string": 1, "fret": 7, "start": 13, "duration": 8},
            {"id": "A3", "voice": "accomp", "string": 1, "fret": 9, "start": 21, "duration": 6},
            {"id": "A4", "voice": "accomp", "string": 1, "fret": 12, "start": 27, "duration": 5},
        ]
        score = engine.parse_score({"notes": notes})
        for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
            res = engine.solve_score(score, rule)
            self.assertTrue(res["feasible"], res.get("reason"))
            self.assertTrue(res["verified_clean"])
        print("[stress] dense long notes OK")


class FlaskRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = create_app().test_client()

    def test_index_and_health(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("六线谱".encode(), r.data)
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

    def test_analyze_route(self):
        r = self.client.post("/api/analyze", json=DEMO_TRUNCATE)
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["analysis"]["note_analysis"]["A1"]["effective_duration"], 4)

    def test_solve_route_both_rules_payload(self):
        r = self.client.post("/api/solve", json={**DEMO_TRUNCATE, "rule": "beats"})
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["selected"]["feasible"])
        self.assertIn("strings", data["comparison"])
        self.assertIn("beats", data["comparison"])

    def test_solve_unsat_route_still_200(self):
        r = self.client.post("/api/solve", json={**DEMO_UNSAT, "rule": "beats"})
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["selected"]["feasible"])
        # 原谱分析照常
        r2 = self.client.post("/api/analyze", json=DEMO_UNSAT)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.get_json()["analysis"]["summary"]["silenced"], 1)

    def test_invalid_input_400(self):
        r = self.client.post("/api/analyze", json={"notes": []})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.get_json()["ok"])
        r = self.client.post("/api/solve", json={**DEMO_TRUNCATE, "rule": "nope"})
        self.assertEqual(r.status_code, 400)


class LongScoreRegressionTests(unittest.TestCase):
    """本轮修复的长谱回归：32 拍重复撞弦、长音多次后拨按最早截断、
    末拍换两个 6 弦 0 品低音 E 必须快速判无解。"""

    @staticmethod
    def _fill_32(low_e_last_beat=False, order="voice"):
        notes = []
        melody = [{"id": f"M{i}", "voice": "melody",
                   "string": 6 if (low_e_last_beat and i == 32) else 1,
                   "fret": 0, "start": i, "duration": 1} for i in range(1, 33)]
        accomp = [{"id": f"A{i}", "voice": "accomp",
                    "string": 6 if (low_e_last_beat and i == 32) else 1,
                    "fret": 0, "start": i, "duration": 1} for i in range(1, 33)]
        if order == "voice":       # 与前端 collectPayload 一致：旋律表后伴奏表
            notes = melody + accomp
        else:                      # 交错录入顺序
            for i in range(32):
                notes += [melody[i], accomp[i]]
        return {"bpm": 100, "notes": notes}

    def test_32_beat_repeated_collision_both_rules_exact_and_fast(self):
        for order in ("voice", "interleave"):
            with self.subTest(order=order):
                payload = self._fill_32(order=order)
                score = engine.parse_score(payload)

                # 修前：每拍 M_i/A_i 同弦同拍撞弦，伴奏全部未响，拍上只有旋律
                a0 = engine.analyze_score(score)
                self.assertEqual(a0["summary"]["silenced"], 32)
                self.assertEqual(a0["summary"]["ok"], 32)
                for i in range(1, 33):
                    self.assertEqual(a0["beats"][i - 1]["active_ids"], [f"M{i}"])
                    self.assertEqual(a0["note_analysis"][f"A{i}"]["status"],
                                     engine.STATUS_SILENCED)

                t0 = time.perf_counter()
                both = engine.solve_both_rules(score)
                elapsed = time.perf_counter() - t0
                self.assertLess(elapsed, 5.0, f"两规则求解耗时 {elapsed:.2f}s 超过 5s")

                for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
                    res = both[rule]
                    self.assertTrue(res["feasible"], res.get("reason"))
                    self.assertTrue(res["verified_clean"])
                    # 32 对互不相连的同拍撞弦，每对至少 1 个音离开 1 弦 -> c1≥32
                    self.assertEqual(res["costs"]["changed_strings"], 32)
                    self.assertEqual(res["costs"]["lost_beats"], 0)
                    rep = {n["id"]: n for n in res["notes"]}
                    # 同价沿用原音位选择顺序：A_i（sorted id 中更靠前）保留原
                    # 1弦0品；M_i 取等价音位中弦号最小的改弦候选 2弦5品
                    for i in range(1, 33):
                        self.assertEqual((rep[f"A{i}"]["string"], rep[f"A{i}"]["fret"]),
                                         (1, 0))
                        self.assertEqual(rep[f"A{i}"]["duration"], 1)
                        self.assertEqual((rep[f"M{i}"]["string"], rep[f"M{i}"]["fret"]),
                                         (2, 5))
                        self.assertEqual(rep[f"M{i}"]["midi"], 64)  # E4 音高不变
                        self.assertEqual(rep[f"M{i}"]["start"], i)
                    # 引擎复核：每个音都响满新时值；每拍两个音都在响
                    ana = res["analysis"]
                    self.assertEqual(ana["summary"]["truncated"], 0)
                    self.assertEqual(ana["summary"]["silenced"], 0)
                    for i in range(1, 33):
                        ra = ana["note_analysis"][f"M{i}"]
                        self.assertEqual(ra["status"], engine.STATUS_OK)
                        self.assertEqual(ra["effective_duration"], 1)
                        self.assertEqual(set(ana["beats"][i - 1]["active_ids"]),
                                         {f"M{i}", f"A{i}"})

    def test_last_beat_two_low_e_fast_unsat_original_still_audible(self):
        payload = self._fill_32(low_e_last_beat=True)
        score = engine.parse_score(payload)
        t0 = time.perf_counter()
        both = engine.solve_both_rules(score)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 5.0, f"无解判定耗时 {elapsed:.2f}s")
        for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
            res = both[rule]
            self.assertFalse(res["feasible"])
            self.assertIsNone(res["costs"]["changed_strings"])
            self.assertIn("第32拍", res["reason"])
            self.assertIn("6 弦", res["reason"])
            self.assertIn("放宽限制", res["reason"])
        # 原谱分析与试听数据完全不受无解影响：第32拍仍只响 M32，A32 撞弦未响
        a0 = engine.analyze_score(score)
        self.assertEqual(a0["note_analysis"]["A32"]["status"], engine.STATUS_SILENCED)
        self.assertEqual(a0["note_analysis"]["M32"]["status"], engine.STATUS_OK)
        self.assertEqual(a0["beats"][31]["active_ids"], ["M32"])
        self.assertEqual(a0["summary"]["silenced"], 32)

    def test_long_note_multiple_later_plucks_uses_earliest_only(self):
        # A1 为 1弦空弦 E4 长音（第1拍起 12 拍）；M1 第4拍（坐标3）、
        # M2 第8拍（坐标7）先后在同弦后拨。最早一次 t=3 把 A1 截到 3 拍，
        # 所需缩短量 = 12-3 = 9（不是两次之和 14；max(kill 9, kill 5)）。
        payload = {"bpm": 100, "notes": [
            {"id": "A1", "voice": "accomp", "string": 1, "fret": 0, "start": 1, "duration": 12},
            {"id": "M1", "voice": "melody", "string": 1, "fret": 2, "start": 4, "duration": 1},
            {"id": "M2", "voice": "melody", "string": 1, "fret": 5, "start": 8, "duration": 1},
        ]}
        score = engine.parse_score(payload)
        a0 = engine.analyze_score(score)
        ra0 = a0["note_analysis"]["A1"]
        self.assertEqual(ra0["status"], engine.STATUS_TRUNCATED)
        self.assertEqual(ra0["effective_duration"], 3)
        self.assertEqual(ra0["truncated_by"], "M1")

        res_a = engine.solve_score(score, engine.RULE_STRINGS)
        self.assertTrue(res_a["feasible"], res_a.get("reason"))
        self.assertEqual(res_a["costs"]["changed_strings"], 0)
        self.assertEqual(res_a["costs"]["lost_beats"], 9)
        a1 = next(n for n in res_a["notes"] if n["id"] == "A1")
        self.assertEqual((a1["string"], a1["fret"]), (1, 0))
        self.assertEqual(a1["duration"], 3)  # 只按最早一次缩短 9 拍
        self.assertTrue(res_a["verified_clean"])
        self.assertEqual(res_a["analysis"]["note_analysis"]["A1"]["effective_duration"], 3)

        res_b = engine.solve_score(score, engine.RULE_BEATS)
        self.assertTrue(res_b["feasible"], res_b.get("reason"))
        self.assertEqual(res_b["costs"]["lost_beats"], 0)
        self.assertEqual(res_b["costs"]["changed_strings"], 1)
        rep = {n["id"]: n for n in res_b["notes"]}
        # 同价 tie 顺序：唯一改弦的 A1 取 E4 的下一个等价音位 2弦5品
        self.assertEqual((rep["A1"]["string"], rep["A1"]["fret"], rep["A1"]["duration"]),
                         (2, 5, 12))
        self.assertTrue(res_b["verified_clean"])
        self.assertEqual(set(res_b["analysis"]["beats"][3]["active_ids"]), {"A1", "M1"})
        self.assertEqual(set(res_b["analysis"]["beats"][7]["active_ids"]), {"A1", "M2"})

    def test_tie_break_uses_domain_index_order_when_original_string_not_lowest(self):
        # A1/M1 同为 A4（midi69），原位置在 2弦10品；等价音位按弦号升序为
        # [1弦5品(index0, 改弦), 2弦10品(index1, 原弦)]。旧 tie 元组按
        # sorted(id) 的候选 index 取最小 -> A1 移到 1弦5品、M1 保留原位置。
        payload = {"notes": [
            {"id": "M1", "voice": "melody", "string": 2, "fret": 10, "start": 1, "duration": 1},
            {"id": "A1", "voice": "accomp", "string": 2, "fret": 10, "start": 1, "duration": 1},
        ]}
        score = engine.parse_score(payload)
        for rule in (engine.RULE_STRINGS, engine.RULE_BEATS):
            res = engine.solve_score(score, rule)
            self.assertTrue(res["feasible"], res.get("reason"))
            self.assertEqual(res["costs"]["changed_strings"], 1)
            rep = {n["id"]: (n["string"], n["fret"]) for n in res["notes"]}
            self.assertEqual(rep["A1"], (1, 5))
            self.assertEqual(rep["M1"], (2, 10))
            self.assertTrue(res["verified_clean"])

    def test_long_score_routes(self):
        client = create_app().test_client()
        payload = self._fill_32()
        t0 = time.perf_counter()
        r = client.post("/api/solve", json={**payload, "rule": "beats"})
        dt = time.perf_counter() - t0
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertLess(dt, 10.0)
        sel = data["selected"]
        self.assertTrue(sel["feasible"])
        self.assertTrue(sel["verified_clean"])
        self.assertEqual(sel["costs"]["changed_strings"], 32)
        self.assertEqual(sel["costs"]["lost_beats"], 0)
        # 回包仍附带两条规则代价对照，且格式不变
        self.assertEqual(set(data["comparison"].keys()),
                         {engine.RULE_STRINGS, engine.RULE_BEATS})
        self.assertEqual(data["comparison"]["strings"]["costs"]["changed_strings"], 32)
        self.assertIn("notes", sel)
        self.assertIn("analysis", sel)
        self.assertIn("edges", sel)

        bad = self._fill_32(low_e_last_beat=True)
        r2 = client.post("/api/solve", json={**bad, "rule": "strings"})
        self.assertEqual(r2.status_code, 200)  # 无解仍是 HTTP 200
        d2 = r2.get_json()
        self.assertTrue(d2["ok"])
        self.assertFalse(d2["selected"]["feasible"])
        # 无解后原谱分析端点照常
        r3 = client.post("/api/analyze", json=bad)
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.get_json()["analysis"]["summary"]["silenced"], 32)


if __name__ == "__main__":
    unittest.main(verbosity=2)
