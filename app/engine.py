"""六线谱截音诊断与修谱引擎（纯标准库）。

约定
----
* 弦号 1..6：1 = 高音 E（最细），6 = 低音 E（最粗），标准定弦。
* 拍号在录入/API 中使用 1-based 整数 ``start``（1 = 第 1 拍）；
  引擎内部换算为 0-based 坐标 ``t0 = start - 1``，音的区间为 ``[t0, t0+duration)``。
* 全谱不超过 32 拍：``start - 1 + duration <= 32``。
* 旋律、伴奏各为单音声部：同一声部内各音区间不得重叠（首尾相接允许）。

音响规则
--------
1. 同一根弦上，后拨的音会截断前音：前音的实际结束时间 = 同弦更晚的可闻拨弦时刻
   与其名义结束时刻的较小值。
2. 同一拍、同一根弦上的撞弦只响旋律：伴奏撞弦音判为“未响”（实际时值 0），
   且该被抑制的拨弦不参与截断其他音。
3. 修谱目标：每个音都响满（修复后的）时值；音高与起拍不变。允许：
   - 改弦：为保持音高，按标准定弦等价音位重算品（仍须 0..12）；
   - 缩短伴奏：新时值为 1..原时值 的整数；旋律时值不变。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------------------------------------------------------------------
# 常量：标准定弦
# ---------------------------------------------------------------------------

MAX_BEATS = 32
MAX_FRET = 12
MIN_FRET = 0

STRINGS: tuple[int, ...] = (1, 2, 3, 4, 5, 6)
# 各空弦的 MIDI 音高（1 弦 = 高音 E4）
OPEN_MIDI: dict[int, int] = {
    1: 64,   # E4  329.63 Hz
    2: 59,   # B3  246.94 Hz
    3: 55,   # G3  196.00 Hz
    4: 50,   # D3  146.83 Hz
    5: 45,   # A2  110.00 Hz
    6: 40,   # E2   82.41 Hz
}
OPEN_NAME: dict[int, str] = {
    1: "E4", 2: "B3", 3: "G3", 4: "D3", 5: "A2", 6: "E2",
}
VOICE_MELODY = "melody"
VOICE_ACCOMP = "accomp"
VOICES: tuple[str, ...] = (VOICE_MELODY, VOICE_ACCOMP)
VOICE_CN: dict[str, str] = {VOICE_MELODY: "旋律", VOICE_ACCOMP: "伴奏"}
VOICE_ALIASES: dict[str, str] = {
    "melody": VOICE_MELODY, "m": VOICE_MELODY, "旋律": VOICE_MELODY, "主旋律": VOICE_MELODY,
    "accomp": VOICE_ACCOMP, "a": VOICE_ACCOMP, "accompaniment": VOICE_ACCOMP,
    "伴奏": VOICE_ACCOMP, "伴奏声部": VOICE_ACCOMP,
}

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

RULE_STRINGS = "strings"   # 改弦音符最少
RULE_BEATS = "beats"       # 伴奏少响总拍数最少
RULE_CN: dict[str, str] = {
    RULE_STRINGS: "改弦音符最少",
    RULE_BEATS: "伴奏比原谱少响总拍数最少",
}


class ScoreError(ValueError):
    """录入数据不合法。"""


# ---------------------------------------------------------------------------
# 音高 / 定弦工具
# ---------------------------------------------------------------------------

def midi_of(string: int, fret: int) -> int:
    return OPEN_MIDI[string] + fret


def freq_of_midi(midi: int, a4: float = 440.0) -> float:
    return a4 * (2.0 ** ((midi - 69) / 12.0))


def note_name_of_midi(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def pitch_label(string: int, fret: int) -> str:
    return note_name_of_midi(midi_of(string, fret))


def positions_for_pitch(midi: int) -> list[dict[str, int]]:
    """同一音高在标准定弦、品 0..12 内的所有等价 (弦, 品) 位置，按弦号升序。"""
    out: list[dict[str, int]] = []
    for s in STRINGS:
        f = midi - OPEN_MIDI[s]
        if MIN_FRET <= f <= MAX_FRET:
            out.append({"string": s, "fret": f})
    return out


def tuning_info() -> list[dict[str, Any]]:
    return [
        {
            "string": s,
            "open_midi": OPEN_MIDI[s],
            "open_name": OPEN_NAME[s],
            "open_freq": round(freq_of_midi(OPEN_MIDI[s]), 2),
        }
        for s in STRINGS
    ]


# ---------------------------------------------------------------------------
# 数据模型与校验
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Note:
    id: str
    voice: str
    string: int
    fret: int
    start: int       # 1-based 起拍
    duration: int    # 整数拍，>=1

    @property
    def t0(self) -> int:
        return self.start - 1

    @property
    def t1(self) -> int:
        return self.start - 1 + self.duration

    @property
    def midi(self) -> int:
        return midi_of(self.string, self.fret)

    @property
    def pitch_name(self) -> str:
        return note_name_of_midi(self.midi)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "voice": self.voice,
            "voice_cn": VOICE_CN[self.voice],
            "string": self.string,
            "fret": self.fret,
            "start": self.start,
            "duration": self.duration,
            "midi": self.midi,
            "pitch": self.pitch_name,
            "freq": round(freq_of_midi(self.midi), 2),
        }


@dataclass
class Score:
    notes: list[Note]
    bpm: int = 100

    def by_id(self) -> dict[str, Note]:
        return {n.id: n for n in self.notes}

    def voice_notes(self, voice: str) -> list[Note]:
        return [n for n in self.notes if n.voice == voice]


def _as_int(value: Any, field: str, *, minimum: Optional[int] = None,
            maximum: Optional[int] = None) -> int:
    if isinstance(value, bool):
        raise ScoreError(f"字段「{field}」必须是整数，不能是布尔值")
    if isinstance(value, int):
        iv = value
    elif isinstance(value, float) and value.is_integer():
        iv = int(value)
    elif isinstance(value, str) and value.strip().lstrip("-").isdigit():
        iv = int(value.strip())
    else:
        raise ScoreError(f"字段「{field}」必须是整数，收到 {value!r}")
    if minimum is not None and iv < minimum:
        raise ScoreError(f"字段「{field}」必须 ≥ {minimum}，收到 {iv}")
    if maximum is not None and iv > maximum:
        raise ScoreError(f"字段「{field}」必须 ≤ {maximum}，收到 {iv}")
    return iv


def parse_score(payload: Any) -> Score:
    """把 API/前端提交的谱面 dict 解析为 :class:`Score`，并做完整校验。"""
    if not isinstance(payload, dict):
        raise ScoreError("请求体必须是 JSON 对象，包含 notes 列表")
    raw_notes = payload.get("notes")
    if not isinstance(raw_notes, list) or not raw_notes:
        raise ScoreError("请至少录入一个音（notes 不能为空）")
    if len(raw_notes) > 128:
        raise ScoreError("音符数量过多（每声部最多 32 个整数拍音，总计不超过 64 个）")

    bpm = _as_int(payload.get("bpm", 100), "速度 bpm", minimum=20, maximum=300)

    notes: list[Note] = []
    seen_ids: set[str] = set()
    auto_seq = 0
    for idx, raw in enumerate(raw_notes, start=1):
        if not isinstance(raw, dict):
            raise ScoreError(f"第 {idx} 个音符必须是对象")
        voice_raw = raw.get("voice", "")
        voice = VOICE_ALIASES.get(str(voice_raw).strip().lower(),
                                  VOICE_ALIASES.get(str(voice_raw).strip()))
        if voice is None:
            raise ScoreError(
                f"第 {idx} 个音符的声部无效（{voice_raw!r}），只能是 melody/旋律 或 accomp/伴奏"
            )

        string = _as_int(raw.get("string"), "弦", minimum=1, maximum=6)
        fret = _as_int(raw.get("fret"), "品", minimum=MIN_FRET, maximum=MAX_FRET)
        start = _as_int(raw.get("start"), "起拍", minimum=1, maximum=MAX_BEATS)
        duration = _as_int(raw.get("duration"), "时值", minimum=1)

        end_coord = start - 1 + duration
        if end_coord > MAX_BEATS:
            raise ScoreError(
                f"第 {idx} 个音符（{VOICE_CN[voice]}，{string}弦{fret}品，第{start}拍起 "
                f"{duration}拍）超出 32 拍范围：结束于第 {end_coord} 拍之后"
            )

        nid = raw.get("id")
        if nid is None or str(nid).strip() == "":
            auto_seq += 1
            nid = f"n{auto_seq}"
        nid = str(nid)
        if nid in seen_ids:
            raise ScoreError(f"音符 id 重复：{nid}")
        seen_ids.add(nid)

        notes.append(Note(id=nid, voice=voice, string=string, fret=fret,
                           start=start, duration=duration))

    # 每个声部必须是单音声部：区间不得重叠（首尾相接允许）
    for voice in VOICES:
        vn = sorted((n for n in notes if n.voice == voice),
                    key=lambda n: (n.t0, n.t1, n.id))
        for prev, cur in zip(vn, vn[1:]):
            if cur.t0 < prev.t1:
                raise ScoreError(
                    f"{VOICE_CN[voice]}声部不是单音声部：{prev.id}（第{prev.start}拍起 "
                    f"{prev.duration}拍）与 {cur.id}（第{cur.start}拍起）在时间上重叠。"
                    f"同一声部的音须依次进行"
                )
    return Score(notes=notes, bpm=bpm)


# ---------------------------------------------------------------------------
# 实际音响分析
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_TRUNCATED = "truncated"
STATUS_SILENCED = "silenced"
STATUS_CN = {
    STATUS_OK: "正常响满",
    STATUS_TRUNCATED: "被截短",
    STATUS_SILENCED: "未响（撞弦）",
}


@dataclass
class NoteAnalysis:
    id: str
    status: str
    nominal_end: int          # 名义结束坐标 t1
    effective_end: int        # 实际结束坐标
    effective_duration: int  # 实际响的拍数
    truncated_by: Optional[str] = None
    collision_with: Optional[str] = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "status_cn": STATUS_CN[self.status],
            "nominal_end": self.nominal_end,
            "effective_end": self.effective_end,
            "effective_duration": self.effective_duration,
            "truncated_by": self.truncated_by,
            "collision_with": self.collision_with,
            "reason": self.reason,
        }


@dataclass
class BeatInfo:
    beat: int                 # 1-based
    coordinate: int
    active_ids: list[str] = field(default_factory=list)
    active: list[dict[str, Any]] = field(default_factory=list)
    truncation_at_beat: list[dict[str, str]] = field(default_factory=list)
    collision_at_beat: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "beat": self.beat,
            "active_ids": self.active_ids,
            "active": self.active,
            "truncation_at_beat": self.truncation_at_beat,
            "collision_at_beat": self.collision_at_beat,
        }


def analyze_score(score: Score) -> dict[str, Any]:
    """计算每个音的实际时值、状态，以及每一拍实际在响的音。"""
    notes = score.notes
    by_id = score.by_id()

    # 1) 同 (弦, 起拍坐标) 撞弦分组
    groups: dict[tuple[int, int], list[Note]] = {}
    for n in notes:
        groups.setdefault((n.string, n.t0), []).append(n)

    silenced: dict[str, Note] = {}        # 被抑制的伴奏音 -> 赢家
    collision_winner: dict[str, Note] = {}  # 赢家 id -> 同组另一音（用于说明）
    # 可闻拨弦事件：(string, time, note_id)；撞弦组只保留旋律赢家的拨弦
    events: list[tuple[int, int, str]] = []

    for (s, t), group in groups.items():
        if len(group) == 1:
            n = group[0]
            events.append((s, t, n.id))
            continue
        melodies = [n for n in group if n.voice == VOICE_MELODY]
        accs = [n for n in group if n.voice == VOICE_ACCOMP]
        if melodies and accs:
            winner = melodies[0]
            loser = accs[0]
            silenced[loser.id] = winner
            collision_winner[winner.id] = loser
            events.append((s, t, winner.id))
        else:
            # 校验已保证同声部不重叠；走到这里说明数据异常，保守处理：全部保留事件
            for n in group:
                events.append((s, t, n.id))

    events_by_string: dict[int, list[tuple[int, str]]] = {}
    for s, t, nid in events:
        events_by_string.setdefault(s, []).append((t, nid))
    for s in events_by_string:
        events_by_string[s].sort()

    # 2) 逐音求实际结束
    results: dict[str, NoteAnalysis] = {}
    for n in notes:
        if n.id in silenced:
            winner = silenced[n.id]
            results[n.id] = NoteAnalysis(
                id=n.id, status=STATUS_SILENCED,
                nominal_end=n.t1, effective_end=n.t0, effective_duration=0,
                collision_with=winner.id,
                reason=(f"第 {n.start} 拍与旋律音 {winner.id}（{winner.string}弦"
                        f"{winner.fret}品 {winner.pitch_name}）在同一根 {n.string} 弦上"
                        f"同拍撞弦，按规则只响旋律，本音未响"),
            )
            continue

        cut_time: Optional[int] = None
        cut_by: Optional[str] = None
        for t, eid in events_by_string.get(n.string, []):
            if t > n.t0 and t < n.t1:
                cut_time, cut_by = t, eid
                break  # 最早的晚拨
        eff_end = min(n.t1, cut_time if cut_time is not None else n.t1)

        if cut_time is not None and eff_end < n.t1:
            cutter = by_id[cut_by]
            cut_beat = cut_time + 1
            results[n.id] = NoteAnalysis(
                id=n.id, status=STATUS_TRUNCATED,
                nominal_end=n.t1, effective_end=eff_end,
                effective_duration=eff_end - n.t0,
                truncated_by=cut_by,
                reason=(f"本音名义响 {n.duration} 拍；第 {cut_beat} 拍 {VOICE_CN[cutter.voice]}"
                        f"音 {cut_by}（{cutter.string}弦{cutter.fret}品 "
                        f"{cutter.pitch_name}）在同一根 {n.string} 弦上后拨，"
                        f"将其截断，实际只响 {eff_end - n.t0} 拍"),
            )
        else:
            extra = ""
            if n.id in collision_winner:
                loser = collision_winner[n.id]
                extra = (f"；第 {n.start} 拍与伴奏音 {loser.id} 同弦撞弦，"
                         f"按规则旋律优先，{loser.id} 未响")
            results[n.id] = NoteAnalysis(
                id=n.id, status=STATUS_OK,
                nominal_end=n.t1, effective_end=n.t1,
                effective_duration=n.duration, reason=f"可响满 {n.duration} 拍{extra}",
            )

    # 3) 每拍实际在响的音（坐标 b = beat-1；区间 [t0, eff_end)）
    beats: list[BeatInfo] = []
    for beat in range(1, MAX_BEATS + 1):
        b = beat - 1
        active_ids: list[str] = []
        active: list[dict[str, Any]] = []
        trunc_marks: list[dict[str, str]] = []
        coll_marks: list[dict[str, str]] = []
        for n in notes:
            ra = results[n.id]
            if ra.status == STATUS_SILENCED:
                if n.t0 == b:
                    coll_marks.append({"note_id": n.id, "with": ra.collision_with or ""})
                continue
            if ra.effective_end < n.t1 and ra.truncated_by and ra.effective_end == b:
                trunc_marks.append({"note_id": n.id, "by": ra.truncated_by})
            if n.t0 <= b < ra.effective_end:
                active_ids.append(n.id)
                active.append({
                    **n.to_dict(),
                    "effective_duration": ra.effective_duration,
                    "status": ra.status,
                })
        beats.append(BeatInfo(
            beat=beat, coordinate=b, active_ids=active_ids, active=active,
            truncation_at_beat=trunc_marks, collision_at_beat=coll_marks,
        ))

    summary = {
        "total_notes": len(notes),
        "ok": sum(1 for r in results.values() if r.status == STATUS_OK),
        "truncated": sum(1 for r in results.values() if r.status == STATUS_TRUNCATED),
        "silenced": sum(1 for r in results.values() if r.status == STATUS_SILENCED),
        "problem_notes": [nid for nid, r in results.items() if r.status != STATUS_OK],
    }
    horizon = max((n.t1 for n in notes), default=0)
    return {
        "bpm": score.bpm,
        "horizon_beats": horizon,
        "notes": [n.to_dict() for n in notes],
        "note_analysis": {nid: r.to_dict() for nid, r in results.items()},
        "beats": [b.to_dict() for b in beats],
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# 修谱求解
# ---------------------------------------------------------------------------

@dataclass
class _Edge:
    a_id: str          # 伴奏音 id
    m_id: str          # 旋律音 id
    kind: str          # 'permanent' | 'soft'
    kill: int = 0      # soft：至少缩短伴奏多少拍（delta）即可消除该冲突
    detail: str = ""


def _cross_edges(score: Score) -> list[_Edge]:
    """构建旋律×伴奏的冲突边。

    permanent：缩短伴奏也无法消除（同拍撞弦，或旋律更早、伴奏后拨截断旋律），
               只能让两音分配到不同弦。
    soft：伴奏更早被旋律后拨截断；把该伴奏缩短 ``kill`` 拍即可让其新结束点
          不晚于旋律起拍，从而无需改弦。
    """
    edges: list[_Edge] = []
    for m in score.voice_notes(VOICE_MELODY):
        for a in score.voice_notes(VOICE_ACCOMP):
            if m.t0 == a.t0:
                edges.append(_Edge(
                    a_id=a.id, m_id=m.id, kind="permanent",
                    detail=f"第{m.start}拍 {m.id} 与 {a.id} 同弦同拍撞弦",
                ))
            elif a.t0 < m.t0:
                gap = m.t0 - a.t0
                if a.duration <= gap:
                    continue  # 伴奏响完才到旋律起拍，本就不截
                kill = a.duration - gap
                edges.append(_Edge(
                    a_id=a.id, m_id=m.id, kind="soft", kill=kill,
                    detail=(f"{a.id} 第{a.start}拍起{a.duration}拍，被第{m.start}拍的 "
                            f"{m.id} 同弦后拨截断；缩短 {kill} 拍可避撞"),
                ))
            else:  # m.t0 < a.t0
                gap = a.t0 - m.t0
                if m.duration <= gap:
                    continue
                edges.append(_Edge(
                    a_id=a.id, m_id=m.id, kind="permanent",
                    detail=(f"旋律 {m.id} 第{m.start}拍起{m.duration}拍，"
                            f"第{a.start}拍伴奏 {a.id} 同弦后拨会截断旋律；"
                            f"旋律时值不可改，缩短伴奏不移动其起拍"),
                ))
    return edges


def solve_score(score: Score, rule: str = RULE_BEATS) -> dict[str, Any]:
    """求给定规则下的最优修谱方案。

    规则 ``strings``：字典序最小化 (改弦音符数, 伴奏少响总拍数)。
    规则 ``beats``  ：字典序最小化 (伴奏少响总拍数, 改弦音符数)。
    同代价时按音符顺序取候选下标字典序，保证结果确定。
    """
    if rule not in RULE_CN:
        raise ScoreError(f"未知修谱规则：{rule!r}")

    notes = score.notes
    ids = [n.id for n in notes]
    note_by_id = score.by_id()
    accomp_ids = [n.id for n in notes if n.voice == VOICE_ACCOMP]

    # 每个音的候选位置（保音高）；候选下标即确定性次序
    domains: dict[str, list[dict[str, Any]]] = {}
    for n in notes:
        positions = positions_for_pitch(n.midi)
        if not any(p["string"] == n.string and p["fret"] == n.fret for p in positions):
            # 理论上不会发生（输入本身合法），保险
            positions.insert(0, {"string": n.string, "fret": n.fret})
        domains[n.id] = [
            {
                "string": p["string"],
                "fret": p["fret"],
                "changed": p["string"] != n.string,
                "index": i,
            }
            for i, p in enumerate(positions)
        ]

    edges = _cross_edges(score)
    perm_adj: dict[str, list[str]] = {i: [] for i in ids}
    soft_incident: dict[str, list[_Edge]] = {i: [] for i in ids}
    for e in edges:
        if e.kind == "permanent":
            perm_adj[e.a_id].append(e.m_id)
            perm_adj[e.m_id].append(e.a_id)
        else:
            soft_incident[e.a_id].append(e)
            soft_incident[e.m_id].append(e)

    order = sorted(
        ids,
        key=lambda i: (-(len(perm_adj[i]) * 3 + len(soft_incident[i])), i),
    )

    # ---- 贪心初始解（给分支定界一个紧上界） ---------------------------------
    def greedy_assignment() -> Optional[dict[str, dict[str, Any]]]:
        assign: dict[str, dict[str, Any]] = {}
        req: dict[str, int] = {a: 0 for a in accomp_ids}
        for nid in order:
            n = note_by_id[nid]
            best_cand = None
            best_local = None
            for cand in domains[nid]:
                if any(cand["string"] == assign[p]["string"]
                       for p in perm_adj[nid] if p in assign):
                    continue
                # 增量计算该选择带来的 req 变化
                trial_req = dict(req)
                for e in soft_incident[nid]:
                    other = e.m_id if nid == e.a_id else e.a_id
                    if other not in assign:
                        continue
                    a_id = e.a_id
                    sa = cand["string"] if nid == a_id else assign[a_id]["string"]
                    sm = cand["string"] if nid == e.m_id else assign[e.m_id]["string"]
                    if sa == sm:
                        trial_req[a_id] = max(trial_req.get(a_id, 0), e.kill)
                c1_add = 1 if cand["changed"] else 0
                c2_total = sum(trial_req.values())
                local = ((c1_add, c2_total) if rule == RULE_STRINGS
                         else (c2_total, c1_add))
                if best_local is None or local < best_local:
                    best_local = local
                    best_cand = cand
            if best_cand is None:
                return None
            assign[nid] = best_cand
            for e in soft_incident[nid]:
                other = e.m_id if nid == e.a_id else e.a_id
                if other not in assign:
                    continue
                if assign[e.a_id]["string"] == assign[e.m_id]["string"]:
                    req[e.a_id] = max(req.get(e.a_id, 0), e.kill)
        return assign

    def costs_of(assign: dict[str, dict[str, Any]]) -> tuple[int, int, dict[str, int]]:
        c1 = sum(1 for i in ids if assign[i]["changed"])
        req: dict[str, int] = {a: 0 for a in accomp_ids}
        for e in edges:
            if e.kind == "soft" and assign[e.a_id]["string"] == assign[e.m_id]["string"]:
                req[e.a_id] = max(req[e.a_id], e.kill)
        c2 = sum(req.values())
        return c1, c2, req

    greedy_assign = greedy_assignment()
    best: Optional[dict[str, Any]] = None
    if greedy_assign is not None:
        g1, g2, _ = costs_of(greedy_assign)
        best = {
            "c1": g1, "c2": g2, "assign": dict(greedy_assign),
            "tie": tuple(greedy_assign[i]["index"] for i in sorted(ids)),
        }

    # ---- 回溯 + 分支定界 -----------------------------------------------------
    assign: dict[str, dict[str, Any]] = {}
    req: dict[str, int] = {a: 0 for a in accomp_ids}

    def tie_key() -> tuple[int, ...]:
        return tuple(assign[i]["index"] for i in sorted(ids))

    def dfs(idx: int, c1: int) -> None:
        nonlocal best
        if best is not None:
            c2_now = sum(req.values())
            if rule == RULE_STRINGS:
                if c1 > best["c1"] or (c1 == best["c1"] and c2_now > best["c2"]):
                    return
            else:
                if c2_now > best["c2"] or (c2_now == best["c2"] and c1 > best["c1"]):
                    return

        if idx == len(order):
            c2 = sum(req.values())
            tk = tie_key()
            key = (c1, c2, tk) if rule == RULE_STRINGS else (c2, c1, tk)
            if best is None:
                best = {"c1": c1, "c2": c2, "assign": dict(assign), "tie": tk}
            else:
                bkey = ((best["c1"], best["c2"], best["tie"])
                        if rule == RULE_STRINGS
                        else (best["c2"], best["c1"], best["tie"]))
                if key < bkey:
                    best = {"c1": c1, "c2": c2, "assign": dict(assign), "tie": tk}
            return

        nid = order[idx]
        # 候选排序：原弦（零改弦代价）优先，其余按弦号
        candidates = sorted(domains[nid],
                            key=lambda c: (0 if not c["changed"] else 1, c["string"]))
        for cand in candidates:
            # 永久冲突边：相邻已分配音必须不同弦
            if any(cand["string"] == assign[p]["string"]
                   for p in perm_adj[nid] if p in assign):
                continue

            undo: list[tuple[str, int]] = []
            assign[nid] = cand
            for e in soft_incident[nid]:
                other = e.m_id if nid == e.a_id else e.a_id
                if other not in assign:
                    continue
                if assign[e.a_id]["string"] == assign[e.m_id]["string"]:
                    old = req[e.a_id]
                    new = max(old, e.kill)
                    if new != old:
                        req[e.a_id] = new
                        undo.append((e.a_id, old))

            dfs(idx + 1, c1 + (1 if cand["changed"] else 0))

            for a_id, old in undo:
                req[a_id] = old
            del assign[nid]

    dfs(0, 0)

    if best is None:
        return {
            "feasible": False,
            "rule": rule,
            "rule_cn": RULE_CN[rule],
            "costs": {"changed_strings": None, "lost_beats": None},
            "reason": _unsat_reason(score, edges, domains),
            "notes": None,
            "analysis": None,
            "edges": [_edge_dict(e) for e in edges],
        }

    chosen: dict[str, dict[str, Any]] = best["assign"]
    _, _, final_req = costs_of(chosen)

    repaired: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    for n in notes:  # 保持录入顺序
        cand = chosen[n.id]
        delta = final_req.get(n.id, 0) if n.voice == VOICE_ACCOMP else 0
        new_duration = n.duration - delta
        assert new_duration >= 1, "缩短伴奏后时值不得小于 1"
        new_midi = midi_of(cand["string"], cand["fret"])
        assert new_midi == n.midi, "改弦必须保持音高"
        row = {
            "id": n.id,
            "voice": n.voice,
            "voice_cn": VOICE_CN[n.voice],
            "string": cand["string"],
            "fret": cand["fret"],
            "start": n.start,
            "duration": new_duration,
            "midi": new_midi,
            "pitch": note_name_of_midi(new_midi),
            "freq": round(freq_of_midi(new_midi), 2),
            "original_string": n.string,
            "original_fret": n.fret,
            "original_duration": n.duration,
            "changed_string": bool(cand["changed"]),
            "shortened_beats": delta,
            "changed": bool(cand["changed"] or delta > 0),
        }
        repaired.append(row)
        if row["changed"]:
            changes.append({
                "id": n.id,
                "voice_cn": VOICE_CN[n.voice],
                "pitch": row["pitch"],
                "string_from": n.string,
                "fret_from": n.fret,
                "string_to": cand["string"],
                "fret_to": cand["fret"],
                "duration_from": n.duration,
                "duration_to": new_duration,
                "changed_string": bool(cand["changed"]),
                "shortened_beats": delta,
            })

    repaired_score = Score(
        notes=[Note(
            id=r["id"], voice=r["voice"], string=r["string"], fret=r["fret"],
            start=r["start"], duration=r["duration"],
        ) for r in repaired],
        bpm=score.bpm,
    )
    repaired_analysis = analyze_score(repaired_score)
    clean = repaired_analysis["summary"]["truncated"] == 0 and \
        repaired_analysis["summary"]["silenced"] == 0

    return {
        "feasible": True,
        "rule": rule,
        "rule_cn": RULE_CN[rule],
        "costs": {
            "changed_strings": best["c1"],
            "lost_beats": best["c2"],
            "changed_note_count": len(changes),
        },
        "notes": repaired,
        "changes": changes,
        "analysis": repaired_analysis,
        "verified_clean": clean,
        "reason": None,
        "edges": [_edge_dict(e) for e in edges],
    }


def _edge_dict(e: _Edge) -> dict[str, Any]:
    return {"a_id": e.a_id, "m_id": e.m_id, "kind": e.kind, "kill": e.kill,
            "detail": e.detail}


def _unsat_reason(score: Score, edges: list[_Edge],
                  domains: dict[str, list[dict[str, Any]]]) -> str:
    """生成可读的无解原因（重点指出无法上色的永久撞弦约束）。"""
    hard = [e for e in edges if e.kind == "permanent"]
    by_id = score.by_id()
    lines = ["无解：按当前约束找不到可行修法。"]
    for e in hard[:4]:
        m, a = by_id[e.m_id], by_id[e.a_id]
        dm = {c["string"] for c in domains[e.m_id]}
        da = {c["string"] for c in domains[e.a_id]}
        same_only = (dm == da and len(dm) == 1) or (len(dm) == 1 and dm == da)
        lines.append(
            f"· 第{m.start}拍 {VOICE_CN[m.voice]} {m.id}（{m.string}弦{m.fret}品 "
            f"{m.pitch_name}，可改弦位 {sorted(dm)}）与 "
            f"第{a.start}拍 {VOICE_CN[a.voice]} {a.id}（{a.string}弦{a.fret}品 "
            f"{a.pitch_name}，可改弦位 {sorted(da)}）存在无法靠缩短伴奏消除的同弦冲突；"
            + ("两音在品数 0–12 内都只能落在同一根弦上，改弦也无法分开。"
               if same_only else "起拍与旋律时值固定，缩短伴奏不能移动后拨位置，"
                                "而等价改弦位无法让这些冲突音全部分到不同弦。")
        )
    if len(hard) > 4:
        lines.append(f"· 另有 {len(hard) - 4} 处同类永久冲突。")
    lines.append("请放宽限制（例如允许调整旋律时值、扩大品数范围或修改音高）后再试；"
                 "原谱的分析与试听仍可正常使用。")
    return "\n".join(lines)


def solve_both_rules(score: Score) -> dict[str, Any]:
    """两条规则各求一次，便于页面对照两项代价。"""
    return {
        RULE_STRINGS: solve_score(score, RULE_STRINGS),
        RULE_BEATS: solve_score(score, RULE_BEATS),
    }
