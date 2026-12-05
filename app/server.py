"""Flask 应用：六线谱截音诊断与修谱网页。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request

from . import engine

APP_DIR = Path(__file__).resolve().parent


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(APP_DIR / "templates"),
        static_folder=str(APP_DIR / "static"),
    )
    app.config["JSON_AS_ASCII"] = False

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/health")
    def health() -> Any:
        return jsonify({"ok": True, "service": "guitar-tab-fixer",
                        "max_beats": engine.MAX_BEATS})

    @app.get("/api/tuning")
    def tuning() -> Any:
        return jsonify({"ok": True, "strings": engine.tuning_info()})

    def _payload() -> dict[str, Any]:
        payload = request.get_json(force=True, silent=True)
        if payload is None:
            payload = request.form.to_dict(flat=True)
            if "notes" in payload and isinstance(payload["notes"], str):
                payload = {"notes": json.loads(payload["notes"]),
                           "bpm": payload.get("bpm", 100)}
        if not isinstance(payload, dict):
            raise engine.ScoreError("请求体必须是 JSON 对象")
        if isinstance(payload.get("score"), dict):
            payload = payload["score"]
        return payload

    def _parse() -> engine.Score:
        return engine.parse_score(_payload())

    @app.post("/api/analyze")
    def analyze() -> Any:
        try:
            score = _parse()
            result = engine.analyze_score(score)
            return jsonify({"ok": True,
                            "score": [n.to_dict() for n in score.notes],
                            "analysis": result})
        except engine.ScoreError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001 - 兜底，避免前端白屏
            return jsonify({"ok": False, "error": f"分析失败：{exc}"}), 500

    @app.post("/api/solve")
    def solve() -> Any:
        try:
            payload = _payload()
            rule = payload.get("rule", engine.RULE_BEATS)
            if rule not in engine.RULE_CN:
                return jsonify({"ok": False,
                                "error": f"未知规则：{rule!r}，可选 {list(engine.RULE_CN)}"}), 400
            # rule 是请求的控制参数，不属于谱面
            score_payload = {k: v for k, v in payload.items() if k != "rule"}
            score = engine.parse_score(score_payload)

            # 两条规则各求一次（内部已做分量分解与精确剪枝，长谱毫秒级），
            # 所选规则直接取对应结果，避免同一规则重复求解。
            both = engine.solve_both_rules(score)
            selected = both[rule]
            comparison = {}
            for r in (engine.RULE_STRINGS, engine.RULE_BEATS):
                res = both[r]
                comparison[r] = {
                    "rule_cn": res["rule_cn"],
                    "feasible": res["feasible"],
                    "costs": res["costs"],
                }
            return jsonify({
                "ok": True,
                "rule": rule,
                "selected": selected,
                "comparison": comparison,
            })
        except engine.ScoreError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "error": f"修谱失败：{exc}"}), 500

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port, debug=False)
