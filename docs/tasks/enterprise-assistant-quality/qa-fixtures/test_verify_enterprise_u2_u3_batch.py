"""verify_enterprise_u2_u3_batch 离线契约回归测试。

范围：仅验证业务批验收脚本自身的多轮顺序、主语-事实绑定、逐轮知识引用、刷新一致性、
真实 Trace / GLM / 检索证据对应、跨用户隔离与防模拟回复断言逻辑。
不访问任何在线服务、数据库、Docker 或模型，不重跑既有静态夹具 7/7，不冒充实测结果。
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify_enterprise_u2_u3_batch as verifier  # noqa: E402


SOURCE_FILE = "SYN-HR-LV-04173-青禾演示员工假期管理办法.md"


def _make_source(index: int, section: str, *, doc_id: str = "syn-doc-04173", score: float = 0.9123) -> dict:
    return {
        "index": index,
        "filename": SOURCE_FILE,
        "section": section,
        "doc_type": "md",
        "type_label": "Markdown",
        "doc_id": doc_id,
        "score": score,
    }


def _make_trace(
    trace_id: str,
    session_id: str,
    *,
    model: str = "glm-4.7-flash",
    provider: str = "zhipu",
    status: str = "success",
    retrieval_hits: list[dict] | None = None,
    include_retrieval_span: bool = True,
    total_tokens: int = 240,
    llm_role: str = "chat",
) -> dict:
    spans: list[dict] = []
    if include_retrieval_span:
        hits = retrieval_hits if retrieval_hits is not None else []
        spans.append({
            "id": f"span-ret-{trace_id}",
            "type": "retrieval",
            "name": "rag_hybrid_retrieve",
            "parent_id": f"span-root-{trace_id}",
            "status": "success",
            "duration_ms": 42,
            "metrics": {"hit_count": len(hits)},
            "output": {"hits": hits},
        })
    spans.append({
        "id": f"span-llm-{trace_id}",
        "type": "llm_call",
        "name": "chat_completion",
        "parent_id": f"span-root-{trace_id}",
        "status": "success" if status == "success" else "error",
        "duration_ms": 620,
        "metrics": {"model_name": model, "provider": provider, "total_tokens": total_tokens},
        "llm_call": {
            "model": model,
            "provider": provider,
            "role": llm_role,
            "prompt_tokens": max(total_tokens - 60, 0),
            "completion_tokens": min(60, total_tokens),
        },
    })
    return {
        "id": trace_id,
        "session_id": f"agent:syn_user_a:{session_id}",
        "status": status,
        "model": {"name": model, "provider": provider},
        "usage": {"total_tokens": total_tokens},
        "summary": {
            "llm_calls": 1 if llm_role not in {"embedding", "rerank"} else 0,
            "retrieval_calls": 1 if include_retrieval_span else 0,
            "span_count": len(spans),
        },
        "spans": spans,
        "children_ids": [],
    }


def _make_turn(
    *,
    question: str,
    answer: str,
    sources: list[dict],
    trace_id: str,
    session_id: str,
    retrieval_hits: list[dict] | None = None,
    include_retrieval_span: bool = True,
    model: str = "glm-4.7-flash",
    provider: str = "zhipu",
    trace_status: str = "success",
    viewer_trace_status: int = 403,
) -> dict:
    rendered_sources = " ".join(
        f"[{s['index']}] {s['filename']} {s.get('section', '')}" for s in sources
    )
    return {
        "input": question,
        "sse_terminal": "done",
        "answer": answer,
        "sources": sources,
        "reply_source": "knowledge_base",
        "trace_id": trace_id,
        "ui_rendered_text": f"{question}\n{answer}",
        "ui_sources_text": rendered_sources,
        "ui_error_alert": "",
        "admin_trace_http_status": 200,
        "viewer_trace_http_status": viewer_trace_status,
        "admin_trace": _make_trace(
            trace_id,
            session_id,
            model=model,
            provider=provider,
            status=trace_status,
            retrieval_hits=retrieval_hits if retrieval_hits is not None else sources,
            include_retrieval_span=include_retrieval_span,
        ),
        "child_traces": [],
    }


def _build_valid_offline_evidence() -> dict:
    """构造满足全部契约的离线合成证据样本（explicitly execution_mode=offline_contract）。"""
    vectors = verifier.load_vectors()
    by_id = {c["id"]: c for c in vectors["cases"]}

    # U2: 3 轮成功多轮追问
    u2_sid = "syn-u2-session-001"
    u2_turns = [
        _make_turn(
            question=by_id["U2"]["turns"][0]["input"],
            answer=(
                "正式员工年假：每个自然年享有 10 天带薪年假，无需提交证明材料，须提前 3 个工作日提交 [1]。\n"
                "病假：每个自然年享有 15 天带薪病假，须提供二级及以上医院出具的病假证明，可在休假开始后 2 个工作日内补交申请 [2]。"
            ),
            sources=[_make_source(1, "1.1 正式员工年假"), _make_source(2, "2.1 病假天数与证明")],
            trace_id="a1b2c3d4e501",
            session_id=u2_sid,
        ),
        _make_turn(
            question=by_id["U2"]["turns"][1]["input"],
            answer="前者即正式员工年假，申请无需提交证明材料，须提前 3 个工作日提交 [1]。",
            sources=[_make_source(1, "1.1 正式员工年假")],
            trace_id="a1b2c3d4e502",
            session_id=u2_sid,
        ),
        _make_turn(
            question=by_id["U2"]["turns"][2]["input"],
            answer="后者即病假，须提供二级及以上医院出具的病假证明，最晚可在休假开始后 2 个工作日内补交申请 [1]。",
            sources=[_make_source(1, "2.1 病假天数与证明")],
            trace_id="a1b2c3d4e503",
            session_id=u2_sid,
        ),
    ]

    # U3: 2 轮（正式员工 → 试用期员工）
    u3_sid = "syn-u3-session-001"
    u3_turns = [
        _make_turn(
            question=by_id["U3"]["turns"][0]["input"],
            answer="按青禾演示员工假期管理办法，正式员工年假每年 10 天，须提前 3 个工作日提交 [1]。",
            sources=[_make_source(1, "1.1 正式员工年假")],
            trace_id="a1b2c3d4e504",
            session_id=u3_sid,
        ),
        _make_turn(
            question=by_id["U3"]["turns"][1]["input"],
            answer="试用期员工每个自然年享有 3 天带薪年假，须提前 1 个工作日提交 [1]。",
            sources=[_make_source(1, "1.2 试用期员工年假")],
            trace_id="a1b2c3d4e505",
            session_id=u3_sid,
        ),
    ]

    # U3-A: 同轮双主语对比
    u3a_sid = "syn-u3a-session-001"
    u3a_turns = [
        _make_turn(
            question=by_id["U3-A"]["turns"][0]["input"],
            answer=(
                "正式员工年假：每个自然年 10 天带薪年假，须提前 3 个工作日提交 [1]。\n"
                "试用期员工年假：每个自然年 3 天带薪年假，须提前 1 个工作日提交 [2]。"
            ),
            sources=[_make_source(1, "1.1 正式员工年假"), _make_source(2, "1.2 试用期员工年假")],
            trace_id="a1b2c3d4e506",
            session_id=u3a_sid,
        ),
    ]

    # U3-B: 资料未说明跨年结转上限
    u3b_sid = "syn-u3b-session-001"
    u3b_turns = [
        _make_turn(
            question=by_id["U3-B"]["turns"][0]["input"],
            answer="当前《青禾演示员工假期管理办法》未说明年假跨年结转上限，这不等于不能结转，也不等于没有上限，请查阅补充制度。",
            sources=[],
            trace_id="a1b2c3d4e507",
            session_id=u3b_sid,
            retrieval_hits=[_make_source(1, "1.1 正式员工年假")],
            include_retrieval_span=True,
        ),
    ]

    def _to_case(case_id: str, sid: str, turns: list[dict]) -> dict:
        history_messages = []
        ui_turns = []
        for t in turns:
            history_messages.append({"role": "user", "content": t["input"]})
            history_messages.append({
                "role": "assistant",
                "content": t["answer"],
                "sources": copy.deepcopy(t["sources"]),
                "reply_source": "knowledge_base",
            })
            ui_turns.append({
                "input": t["input"],
                "answer": t["answer"],
                "sources": copy.deepcopy(t["sources"]),
                "ui_error_alert": "",
            })
        return {
            "id": case_id,
            "session_id": sid,
            "turns": turns,
            "after_refresh": {
                "session_id": sid,
                "history_http_status": 200,
                "history_messages": history_messages,
                "ui_turns": ui_turns,
            },
            "cross_user_isolation": {
                "other_user_http_status": 404,
                "other_user_messages": [],
            },
        }

    return {
        "execution_mode": "offline_contract",
        "environment": {
            "frontend_revision": "8b8903d",
            "backend_revision": "8b8903dcc5952ab503a72231f31bb87ccc707802",
            "data_origin": "synthetic",
            "chat_route": "/api/chat/agent/stream",
            "auth_bypass": False,
        },
        "other_user_canaries": ["SYN-OTHER-USER-SECRET-991", "other-user-session-xyz"],
        "cases": [
            _to_case("U2", u2_sid, u2_turns),
            _to_case("U3", u3_sid, u3_turns),
            _to_case("U3-A", u3a_sid, u3a_turns),
            _to_case("U3-B", u3b_sid, u3b_turns),
        ],
    }


class VerifyEnterpriseU2U3BatchTest(unittest.TestCase):
    def test_valid_full_batch_passes_and_is_marked_offline_contract(self):
        evidence = _build_valid_offline_evidence()
        report = verifier.verify_batch_evidence(evidence)
        result = report.to_dict()
        self.assertTrue(report.passed, msg=f"unexpected failures: {result['failures']}")
        self.assertEqual(result["verification_scope"], "offline_contract")
        self.assertFalse(result["is_live_acceptance"])

    def test_rejects_wrong_citation_and_swapped_subject_facts(self):
        # U2 第 2 轮（前者）错引 2.1
        ev1 = _build_valid_offline_evidence()
        ev1["cases"][0]["turns"][1]["sources"] = [_make_source(1, "2.1 病假天数与证明")]
        r1 = verifier.verify_batch_evidence(ev1, selected_cases=["U2"])
        self.assertFalse(r1.passed)
        self.assertTrue(any(f.scope == "U2.turn2.citation_sections" for f in r1.failures))

        # U3-A 互换正式员工(10天/3天)与试用期员工(3天/1天)事实
        ev2 = _build_valid_offline_evidence()
        ev2["cases"][2]["turns"][0]["answer"] = (
            "正式员工年假：每年 3 天带薪年假，须提前 1 个工作日提交 [1]。\n"
            "试用期员工年假：每年 10 天带薪年假，须提前 3 个工作日提交 [2]。"
        )
        r2 = verifier.verify_batch_evidence(ev2, selected_cases=["U3-A"])
        self.assertFalse(r2.passed)
        scopes = {f.scope for f in r2.failures}
        self.assertIn("U3-A.turn1.no_fact_swap[1.1]", scopes)
        self.assertIn("U3-A.turn1.no_fact_swap[1.2]", scopes)

    def test_rejects_u3b_fabricated_limit_unrelated_citation_and_fake_zero_retrieval(self):
        # 编造上限天数 + 误引 1.1
        ev1 = _build_valid_offline_evidence()
        ev1["cases"][3]["turns"][0]["answer"] = "根据规定，年假跨年结转上限为 5 天，未说明部分按年假执行 [1]。"
        ev1["cases"][3]["turns"][0]["sources"] = [_make_source(1, "1.1 正式员工年假")]
        r1 = verifier.verify_batch_evidence(ev1, selected_cases=["U3-B"])
        self.assertFalse(r1.passed)
        scopes = {f.scope for f in r1.failures}
        self.assertIn("U3-B.turn1.no_fabricated_limit", scopes)
        self.assertIn("U3-B.turn1.no_unrelated_citation", scopes)

        # Trace 明确未执行检索，却回答检索无结果
        ev2 = _build_valid_offline_evidence()
        ev2["cases"][3]["turns"][0]["answer"] = "知识库检索无结果，未说明年假跨年结转上限。"
        ev2["cases"][3]["turns"][0]["admin_trace"] = _make_trace(
            "a1b2c3d4e507", "syn-u3b-session-001", include_retrieval_span=False,
        )
        r2 = verifier.verify_batch_evidence(ev2, selected_cases=["U3-B"])
        self.assertFalse(r2.passed)
        self.assertTrue(any(f.scope == "U3-B.turn1.trace_retrieval_u3b_state" for f in r2.failures))

    def test_rejects_refresh_duplicates_lost_turns_and_lost_citations(self):
        # 刷新后丢失最后一轮
        ev1 = _build_valid_offline_evidence()
        ev1["cases"][0]["after_refresh"]["history_messages"] = ev1["cases"][0]["after_refresh"]["history_messages"][:-2]
        r1 = verifier.verify_batch_evidence(ev1, selected_cases=["U2"])
        self.assertFalse(r1.passed)
        self.assertTrue(any(f.scope == "U2.refresh_history_structure" for f in r1.failures))

        # 刷新后重复轮次
        ev2 = _build_valid_offline_evidence()
        ev2["cases"][1]["after_refresh"]["history_messages"].extend(
            copy.deepcopy(ev2["cases"][1]["after_refresh"]["history_messages"][-2:])
        )
        r2 = verifier.verify_batch_evidence(ev2, selected_cases=["U3"])
        self.assertFalse(r2.passed)
        self.assertTrue(any(f.scope == "U3.refresh_history_structure" for f in r2.failures))

        # 刷新后丢失第 2 轮引用
        ev3 = _build_valid_offline_evidence()
        ev3["cases"][1]["after_refresh"]["history_messages"][3]["sources"] = []
        r3 = verifier.verify_batch_evidence(ev3, selected_cases=["U3"])
        self.assertFalse(r3.passed)
        self.assertTrue(any(f.scope == "U3.refresh_history_parity" for f in r3.failures))

    def test_rejects_simulated_reply_8088_substitution_and_historical_failed_trace(self):
        # 8088 本地模型冒充聊天模型
        ev1 = _build_valid_offline_evidence()
        ev1["cases"][1]["turns"][0]["admin_trace"] = _make_trace(
            "a1b2c3d4e504", "syn-u3-session-001", model="bge-m3-local-8088", provider="local-8088",
        )
        r1 = verifier.verify_batch_evidence(ev1, selected_cases=["U3"])
        self.assertFalse(r1.passed)
        self.assertTrue(any(f.scope == "U3.turn1.trace_real_glm" for f in r1.failures))

        # 复用已证历史失败 Trace f1abfacd3c6a
        ev2 = _build_valid_offline_evidence()
        ev2["cases"][1]["turns"][0]["trace_id"] = "f1abfacd3c6a"
        ev2["cases"][1]["turns"][0]["admin_trace"]["id"] = "f1abfacd3c6a"
        r2 = verifier.verify_batch_evidence(ev2, selected_cases=["U3"])
        self.assertFalse(r2.passed)
        self.assertTrue(any(f.scope == "U3.turn1.trace_id_valid" for f in r2.failures))

        # 模拟回复标记
        ev3 = _build_valid_offline_evidence()
        ev3["cases"][1]["turns"][0]["answer"] = "[MOCK] 正式员工年假每年 10 天，须提前 3 个工作日提交 [1]。"
        r3 = verifier.verify_batch_evidence(ev3, selected_cases=["U3"])
        self.assertFalse(r3.passed)
        self.assertTrue(any(f.scope == "U3.turn1.no_simulated_reply" for f in r3.failures))

    def test_rejects_cross_user_leak_trace_authz_breach_and_debug_leak(self):
        ev = _build_valid_offline_evidence()
        # 跨用户内容混入刷新后历史 + 跨用户读接口误返回消息 + 普通用户读 Trace 返回 200 + 来源卡泄露 doc_id
        ev["cases"][0]["after_refresh"]["history_messages"][1]["content"] += " SYN-OTHER-USER-SECRET-991"
        ev["cases"][0]["cross_user_isolation"] = {
            "other_user_http_status": 200,
            "other_user_messages": [{"role": "user", "content": "leaked"}],
        }
        ev["cases"][0]["turns"][0]["viewer_trace_http_status"] = 200
        ev["cases"][0]["turns"][0]["ui_sources_text"] += " doc_id=syn-doc-04173 score=0.9123"
        ev["cases"][0]["turns"][0]["ui_rendered_text"] += " trace=a1b2c3d4e501"
        r = verifier.verify_batch_evidence(ev, selected_cases=["U2"])
        self.assertFalse(r.passed)
        scopes = {f.scope for f in r.failures}
        self.assertIn("U2.refresh_history_no_cross_user", scopes)
        self.assertIn("U2.cross_user_read_blocked", scopes)
        self.assertIn("U2.turn1.trace_viewer_denied", scopes)
        self.assertIn("U2.turn1.citation_ui_clean", scopes)
        self.assertIn("U2.turn1.trace_id_not_leaked_in_ui", scopes)

    def test_rejects_version_mismatch_and_non_synthetic_environment(self):
        ev = _build_valid_offline_evidence()
        ev["environment"]["frontend_revision"] = "53334638"
        ev["environment"]["backend_revision"] = "c7d6729"
        ev["environment"]["data_origin"] = "shared_prod"
        r = verifier.verify_batch_evidence(ev, selected_cases=["U3"])
        self.assertFalse(r.passed)
        scopes = {f.scope for f in r.failures}
        self.assertIn("env.same_version", scopes)
        self.assertIn("env.synthetic_only", scopes)

    def test_cli_blocks_without_live_entry_and_audits_file(self):
        # 缺少运行入口时返回退出码 2（BLOCKED），绝不假通过
        self.assertEqual(verifier.main(["--mode", "live"]), 2)
        self.assertEqual(verifier.main(["--mode", "audit"]), 2)

        with tempfile.TemporaryDirectory() as tmpdir:
            ev_path = Path(tmpdir) / "evidence.json"
            out_path = Path(tmpdir) / "report.json"
            ev_path.write_text(
                json.dumps(_build_valid_offline_evidence(), ensure_ascii=False),
                encoding="utf-8",
            )
            rc = verifier.main([
                "--mode", "audit",
                "--evidence", str(ev_path),
                "--cases", "U2,U3",
                "--output", str(out_path),
            ])
            self.assertEqual(rc, 0)
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["passed"])
            self.assertFalse(saved["is_live_acceptance"])


if __name__ == "__main__":
    unittest.main()
