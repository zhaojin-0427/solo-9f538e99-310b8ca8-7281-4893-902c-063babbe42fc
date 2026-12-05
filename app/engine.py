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


def _connected_components(ids: list[str],
                          adjacency: dict[str, list[str]]) -> list[list[str]]:
    """无向图连通分量（``adjacency`` 给出每个 id 的邻接 id）。"""
    seen: set[str] = set()
    components: list[list[str]] = []
    for start in ids:
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        comp: list[str] = []
        while stack:
            u = stack.pop()
            comp.append(u)
            for v in adjacency.get(u, []):
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        components.append(comp)
    return components


def _min_vertex_cover_bipartite(lr_adj: dict[str, list[str]],
                                left: list[str], right: list[str]) -> int:
    """二分图最小点覆盖大小 = 最大匹配大小（Kőnig 定理），Kuhn 增广实现。

    用于给「至少还要改多少个弦位」提供可采纳下界：所有边都在旋律×伴奏
    二分图上，规模 ≤32/侧，递归增广足够快。
    """
    match_right: dict[str, str] = {}

    def augment(u: str, seen: set[str]) -> bool:
        for v in lr_adj.get(u, []):
            if v in seen:
                continue
            seen.add(v)
            matched_u = match_right.get(v)
            if matched_u is None or augment(matched_u, seen):
                match_right[v] = u
                return True
        return False

    matching = 0
    for u in left:
        if augment(u, set()):
            matching += 1
    return matching


def solve_score(score: Score, rule: str = RULE_BEATS) -> dict[str, Any]:
    """求给定规则下的精确最优修谱方案。

    长谱（≤32 拍、双单音声部、≤64 音、每个音等价音位 ≤3）下旧版全局回溯
    会在「32 对同拍同弦、音位域完全相同」的谱面上爆炸（3^32 个前缀）。
    这里改为「连通分量分解 + 二分图一侧枚举」的精确搜索，结果口径与旧求解器
    完全一致：

    1. **分量分解求最优代价对**：把全部旋律×伴奏边（永久边 + 软边）构成的
       冲突图拆成连通分量。代价 ``(c1=改弦音符数, c2=伴奏少响总拍数)`` 对
       分量可加。每个分量利用「图是旋律×伴奏二分图」的性质：固定全部旋律
       弦位后，各伴奏音相互独立、可逐音取局部最优，因此阶段一只在旋律侧
       （≤32 变量、域 ≤3）做带可采纳下界（含永久图最小点覆盖/最大匹配
       下界与软边 max-kill 下界）的分支定界，求本规则字典序最优代价对。
       任一分量不存在合法分弦即整体无解（并定位坏分量）。
    2. **同价 tie-break（分量内）**：在分量最优代价对约束下，按
       ``sorted(分量 id)`` 顺序、每个音按候选音位下标（``positions_for_pitch``
       的弦号升序）做带剪枝 DFS，取第一个命中最优代价的叶子。各分量独立
       的字典序最小合并起来，等价于旧实现对全局
       ``tuple(assign[i]['index'] for i in sorted(ids))`` 取最小的音位选择
       顺序（全局 id 序在分量内的投影就是该分量自己的 sorted 序）；
       3026 组随机/同构谱与旧求解器的选中音位、时值逐项一致。

    同一伴奏音有多条同弦后拨软边时，缩短量只取最大 ``kill``（对应最早一次
    后拨），不重复累加。

    规则 ``strings``：字典序最小化 ``(c1, c2)``（同价再比 tie）。
    规则 ``beats``  ：字典序最小化 ``(c2, c1)``（同价再比 tie）。
    """
    if rule not in RULE_CN:
        raise ScoreError(f"未知修谱规则：{rule!r}")

    notes = score.notes
    ids = [n.id for n in notes]
    note_by_id = score.by_id()
    accomp_ids = [n.id for n in notes if n.voice == VOICE_ACCOMP]

    # ---- 每个音的保音高候选音位；list 下标即旧 tie-break 用的 index ----------
    domains: dict[str, list[dict[str, Any]]] = {}
    orig_string: dict[str, int] = {}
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
        orig_string[n.id] = n.string

    edges = _cross_edges(score)
    perm_adj: dict[str, list[str]] = {i: [] for i in ids}
    soft_incident: dict[str, list[_Edge]] = {i: [] for i in ids}
    graph_adj: dict[str, list[str]] = {i: [] for i in ids}
    for e in edges:
        graph_adj[e.a_id].append(e.m_id)
        graph_adj[e.m_id].append(e.a_id)
        if e.kind == "permanent":
            perm_adj[e.a_id].append(e.m_id)
            perm_adj[e.m_id].append(e.a_id)
        else:
            soft_incident[e.a_id].append(e)
            soft_incident[e.m_id].append(e)

    components = _connected_components(ids, graph_adj)
    comp_members: list[list[str]] = list(components)

    def candidates_search_order(nid: str) -> list[dict[str, Any]]:
        """阶段一搜索顺序：原弦候选（零改弦）最先，其余按弦号升序。"""
        return sorted(domains[nid],
                      key=lambda c: (0 if not c["changed"] else 1, c["string"]))

    def fresh_req() -> dict[str, int]:
        # 同一伴奏音的多条软边只取最大 kill —— 即最早一次同弦后拨所需缩短量
        return {a: 0 for a in accomp_ids}

    def soft_update(nid: str,
                    assign: dict[str, dict[str, Any]],
                    req: dict[str, int]) -> list[tuple[str, int]]:
        """nid 已写入 assign 后，增量计入已齐端点的软边 max-kill。"""
        undo: list[tuple[str, int]] = []
        for e in soft_incident[nid]:
            other = e.m_id if nid == e.a_id else e.a_id
            if other not in assign:
                continue
            if assign[e.a_id]["string"] == assign[e.m_id]["string"]:
                a_id = e.a_id
                old = req.get(a_id, 0)
                new = max(old, e.kill)
                if new != old:
                    req[a_id] = new
                    undo.append((a_id, old))
        return undo

    def soft_rollback(undo: list[tuple[str, int]], req: dict[str, int]) -> None:
        for a_id, old in undo:
            req[a_id] = old

    def perm_conflict(nid: str, cand: dict[str, Any],
                      assign: dict[str, dict[str, Any]]) -> bool:
        return any(cand["string"] == assign[p]["string"]
                   for p in perm_adj[nid] if p in assign)

    def c1_lower_bound(assigned_c1: int, unassigned: list[str],
                       assign: dict[str, dict[str, Any]]) -> int:
        """剩余改弦数（c1）的可采纳下界。

        = 已累计改弦数 + 不可避免的改动：
        (a) 原弦候选已被「已分配永久邻接」占住同一弦的未分配音，必改；
        (b) 其余未分配音中，两端原弦相同的永久边构成二分图 H，每条边至少
            一端改弦，故额外改动 ≥ H 的最小点覆盖 = 最大匹配。
        """
        lb = assigned_c1
        active: list[str] = []
        for v in unassigned:
            blocked = any(assign[p]["string"] == orig_string[v]
                          for p in perm_adj[v] if p in assign)
            if blocked:
                lb += 1
            else:
                active.append(v)
        left = [v for v in active if note_by_id[v].voice == VOICE_MELODY]
        right = {v for v in active if note_by_id[v].voice == VOICE_ACCOMP}
        lr_adj: dict[str, list[str]] = {v: [] for v in left}
        for v in left:
            ov = orig_string[v]
            for p in perm_adj[v]:
                if p in right and orig_string[p] == ov:
                    lr_adj[v].append(p)
        lb += _min_vertex_cover_bipartite(lr_adj, left, sorted(right))
        return lb

    def rule_key(c1: int, c2: int) -> tuple[int, int]:
        return (c1, c2) if rule == RULE_STRINGS else (c2, c1)

    def solve_component(comp: list[str]):
        """单个连通分量：先求规则序最优代价对，再求同价下 tie 元组最小的分配。

        返回 ``((c1, c2), assign)``；分量无合法分弦时返回 ``None``。
        各分量独立择优后合并，与旧全局回溯的
        ``tuple(index for id in sorted(ids))`` 全局字典序等价
        （全局 id 序在分量内的投影就是各分量自己的 sorted 序）。
        """
        # 冲突图是旋律×伴奏二分图：固定全部旋律弦位后，每个伴奏音的可行性只
        # 受其旋律邻接约束影响、代价只含自身软边 max-kill，因此各伴奏可独立
        # 取局部最优。阶段一只在旋律侧（每声部 ≤32、候选 ≤3）分支定界，
        # 叶节点逐伴奏局部择优，搜索树深度与分支都显著更小。
        m_order = sorted(
            [v for v in comp if note_by_id[v].voice == VOICE_MELODY],
            key=lambda i: (-(len(perm_adj[i]) * 3 + len(soft_incident[i])), i),
        )
        a_ids_comp = [v for v in comp if note_by_id[v].voice == VOICE_ACCOMP]
        m_assign: dict[str, dict[str, Any]] = {}
        best_key: Optional[tuple[int, int]] = None
        best_pair: Optional[tuple[int, int]] = None

        def accomp_local_best(a_id: str,
                              m_strings: dict[str, int]
                              ) -> Optional[tuple[int, int]]:
            """固定旋律弦位后，伴奏 a 的规则序局部最优键。

            键的两个分量按规则交换：strings -> (改弦标记, 缩短量)；
            beats -> (缩短量, 改弦标记)。同价按候选下标（弦号升序）取最先。
            """
            forbidden = {m_strings[m] for m in perm_adj[a_id] if m in m_strings}
            best_local: Optional[tuple[int, int]] = None
            for cand in domains[a_id]:
                if cand["string"] in forbidden:
                    continue
                r = 0
                for e in soft_incident[a_id]:
                    ms = m_strings.get(e.m_id)
                    # 同一伴奏音多次同弦后拨：只按最早一次（最大 kill）计缩短量
                    if ms is not None and ms == cand["string"] and e.kill > r:
                        r = e.kill
                c1a = 1 if cand["changed"] else 0
                local = (c1a, r) if rule == RULE_STRINGS else (r, c1a)
                if best_local is None or local < best_local:
                    best_local = local
            return best_local

        def leaf_cost() -> Optional[tuple[int, int]]:
            m_strings = {m: m_assign[m]["string"] for m in m_order}
            c1 = sum(1 for m in m_order if m_assign[m]["changed"])
            c2 = 0
            for a in a_ids_comp:
                local = accomp_local_best(a, m_strings)
                if local is None:
                    return None  # 该旋律分配下有伴奏无合法分弦
                if rule == RULE_STRINGS:
                    c1a, r = local
                else:
                    r, c1a = local
                c1 += c1a
                c2 += r
            return c1, c2

        def node_lb(idx: int, c1m_now: int) -> tuple[int, int]:
            """旋律前缀下分量总代价 (c1, c2) 的可采纳下界。"""
            m_strings = {m: m_assign[m]["string"] for m in m_order[:idx]}
            lb_c1 = c1m_now
            lb_c2 = 0
            for a in a_ids_comp:
                forbidden = {m_strings[m] for m in perm_adj[a] if m in m_strings}
                if orig_string[a] in forbidden:
                    lb_c1 += 1  # 原弦候选已被已分配永久旋律邻接堵住
                best_known_r: Optional[int] = None
                for cand in domains[a]:
                    if cand["string"] in forbidden:
                        continue
                    r_known = 0
                    for e in soft_incident[a]:
                        ms = m_strings.get(e.m_id)
                        if ms is not None and ms == cand["string"] and e.kill > r_known:
                            r_known = e.kill
                    if best_known_r is None or r_known < best_known_r:
                        best_known_r = r_known
                if best_known_r is not None:
                    # 最终 r_a 不会小于「已齐软边」给出的最小已知 max
                    lb_c2 += best_known_r
            return lb_c1, lb_c2

        def dfs_melody(idx: int, c1m: int) -> None:
            nonlocal best_key, best_pair
            if best_key is not None:
                lb1, lb2 = node_lb(idx, c1m)
                if rule_key(lb1, lb2) >= best_key:
                    return
            if idx == len(m_order):
                cost = leaf_cost()
                if cost is not None:
                    c1, c2 = cost
                    key = rule_key(c1, c2)
                    if best_key is None or key < best_key:
                        best_key, best_pair = key, (c1, c2)
                return
            m = m_order[idx]
            for cand in candidates_search_order(m):
                m_assign[m] = cand
                dfs_melody(idx + 1, c1m + (1 if cand["changed"] else 0))
                del m_assign[m]

        dfs_melody(0, 0)
        if best_pair is None:
            return None
        t1, t2 = best_pair

        # ---- 阶段二：按分量内 sorted(id) × 候选下标序找首个命中最优的叶子 ----
        tie_order = sorted(comp)
        comp_acc = [a for a in comp if note_by_id[a].voice == VOICE_ACCOMP]
        tassign: dict[str, dict[str, Any]] = {}
        treq = fresh_req()
        tie_found: Optional[dict[str, dict[str, Any]]] = None

        def dfs_tie(idx: int, c1: int) -> bool:
            nonlocal tie_found
            c2_now = sum(treq[a] for a in comp_acc)
            if c1 > t1 or c2_now > t2:
                return False
            if c1_lower_bound(c1, tie_order[idx:], tassign) > t1:
                return False
            if idx == len(tie_order):
                if c1 == t1 and c2_now == t2:
                    tie_found = dict(tassign)
                    return True
                return False
            nid = tie_order[idx]
            for cand in domains[nid]:  # 严格按旧 tie-break 的候选下标（弦号升序）
                if perm_conflict(nid, cand, tassign):
                    continue
                tassign[nid] = cand
                undo = soft_update(nid, tassign, treq)
                if dfs_tie(idx + 1, c1 + (1 if cand["changed"] else 0)):
                    return True
                soft_rollback(undo, treq)
                del tassign[nid]
            return False

        if not dfs_tie(0, 0) or tie_found is None:
            # 理论不可达：阶段一已证明该分量目标可达
            raise RuntimeError("修谱求解内部错误：分量 tie-break 未命中最优代价")
        return (t1, t2), tie_found

    # ---- 逐分量求解并合并 ----------------------------------------------------
    chosen: dict[str, dict[str, Any]] = {}
    comp_target: list[tuple[int, int]] = []
    bad_components: list[list[str]] = []
    for comp in comp_members:
        solved = solve_component(comp)
        if solved is None:
            bad_components.append(comp)
            continue
        pair, comp_assign = solved
        comp_target.append(pair)
        chosen.update(comp_assign)

    if bad_components:
        return {
            "feasible": False,
            "rule": rule,
            "rule_cn": RULE_CN[rule],
            "costs": {"changed_strings": None, "lost_beats": None},
            "reason": _unsat_reason(score, edges, domains, bad_components),
            "notes": None,
            "analysis": None,
            "edges": [_edge_dict(e) for e in edges],
        }

    target_c1 = sum(pair[0] for pair in comp_target)
    target_c2 = sum(pair[1] for pair in comp_target)

    def costs_of(assign: dict[str, dict[str, Any]]) -> tuple[int, int, dict[str, int]]:
        c1 = sum(1 for i in ids if assign[i]["changed"])
        req = fresh_req()
        for e in edges:
            if e.kind == "soft" and assign[e.a_id]["string"] == assign[e.m_id]["string"]:
                req[e.a_id] = max(req[e.a_id], e.kill)
        return c1, sum(req.values()), req

    best_c1, best_c2, final_req = costs_of(chosen)
    assert (best_c1, best_c2) == (target_c1, target_c2), "求解代价与阶段一最优不一致"

    # ---- 构造新谱（保持录入顺序）并交同一分析引擎复核 -------------------------
    repaired: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    for n in notes:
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
            "changed_strings": best_c1,
            "lost_beats": best_c2,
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
                  domains: dict[str, list[dict[str, Any]]],
                  bad_components: Optional[list[list[str]]] = None) -> str:
    """生成可读的无解原因：优先指出「单条永久边即无法分弦」的根因（如末拍
    两个 6 弦 0 品低音 E），其次报告坏分量内的永久冲突。"""
    by_id = score.by_id()
    hard = [e for e in edges if e.kind == "permanent"]
    lines = ["无解：按当前约束找不到可行修法。"]

    def domain_strings(nid: str) -> set[int]:
        return {c["string"] for c in domains[nid]}

    # 1) 根因一：某条永久边两端的可改弦位是同一个单元素集合（分弦不可能）
    singleton_roots: list[tuple[_Edge, set[int]]] = []
    for e in hard:
        dm, da = domain_strings(e.m_id), domain_strings(e.a_id)
        if dm == da and len(dm) == 1:
            singleton_roots.append((e, dm))

    shown = 0
    reported: set[tuple[str, str]] = set()
    for e, only in singleton_roots[:4]:
        m, a = by_id[e.m_id], by_id[e.a_id]
        s = next(iter(only))
        reported.add((e.a_id, e.m_id))
        lines.append(
            f"· 第{m.start}拍 {VOICE_CN[m.voice]} {m.id}（{m.string}弦{m.fret}品 "
            f"{m.pitch_name}）与第{a.start}拍 {VOICE_CN[a.voice]} {a.id}（{a.string}弦"
            f"{a.fret}品 {a.pitch_name}）同弦同拍/后拨冲突，而这两个音在品数 0–12 内"
            f"都只能落在 {s} 弦这一个音位，改弦也无法把它们分开；缩短伴奏不能移动"
            f"起拍、也不能消除同拍撞弦。"
        )
        shown += 1

    # 2) 根因二：某个连通分量的永久弦色约束整体无解（列表着色冲突）
    if shown < 4 and bad_components:
        bad_ids: set[str] = set()
        for comp in bad_components:
            bad_ids.update(comp)
        comp_hard = [e for e in hard
                     if e.a_id in bad_ids and e.m_id in bad_ids
                     and (e.a_id, e.m_id) not in reported]
        for e in comp_hard[:4 - shown]:
            m, a = by_id[e.m_id], by_id[e.a_id]
            dm, da = sorted(domain_strings(e.m_id)), sorted(domain_strings(e.a_id))
            lines.append(
                f"· 第{m.start}拍 {VOICE_CN[m.voice]} {m.id}（{m.string}弦{m.fret}品 "
                f"{m.pitch_name}，可改弦位 {dm}）与第{a.start}拍 {VOICE_CN[a.voice]} "
                f"{a.id}（{a.string}弦{a.fret}品 {a.pitch_name}，可改弦位 {da}）存在"
                f"无法靠缩短伴奏消除的同弦冲突；等价改弦位的组合无法让整个冲突分量"
                f"全部落到不同弦。"
            )
            shown += 1

    # 3) 兜底：列出前几条永久冲突
    if shown == 0:
        for e in hard[:4]:
            m, a = by_id[e.m_id], by_id[e.a_id]
            dm, da = sorted(domain_strings(e.m_id)), sorted(domain_strings(e.a_id))
            lines.append(
                f"· 第{m.start}拍 {VOICE_CN[m.voice]} {m.id}（{m.string}弦{m.fret}品 "
                f"{m.pitch_name}，可改弦位 {dm}）与第{a.start}拍 {VOICE_CN[a.voice]} "
                f"{a.id}（{a.string}弦{a.fret}品 {a.pitch_name}，可改弦位 {da}）存在"
                f"无法靠缩短伴奏消除的同弦冲突。"
            )

    if len(hard) > 4 and not singleton_roots:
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
