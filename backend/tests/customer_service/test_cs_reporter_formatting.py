from backend.customer_service.reporter import _assemble_answer
from backend.customer_service.knowledge.answer_decision import CAUTIOUS_SUFFIX


def test_knowledge_answer_hides_rag_metadata_and_shows_readable_sources():
    answer = _assemble_answer(
        {},
        {
            "expert": "knowledge",
            "response_draft": (
                "1.5%的手续费。费用如下。3.5元起收。"
                "1.没有固定响应时限。[E3]2.客服系统未登记固定服务时长。"
                "[E2]3.政策要求不要承诺具体时限。[E4]推荐答复口径："
                "以页面显示的排队状态为准。\n\n---\n\n"
                "### 参考文献\n\n"
                "2. **客服政策_v1.1.md** (制度规范) — 相关度: 0.93 [已过滤]\n"
                "3. **退款常见问题.md** (FAQ) — 相关度: 0.84 [已过滤]\n\n"
                "---\n参考来源:\n1. ce62969443"
                f"{CAUTIOUS_SUFFIX}"
            ),
            "evidence": [
                {
                    "source": "ce62969443",
                    "doc_id": "ce62969443",
                    "score": 0.93,
                },
            ],
        },
        "ai_active",
        {},
    )

    assert "1. 没有固定响应时限。" in answer
    assert "2. 客服系统未登记固定服务时长。" in answer
    assert "3. 政策要求不要承诺具体时限。" in answer
    assert "**推荐答复口径：**" in answer
    assert "3.5元起收" in answer
    assert "1.5%" in answer
    assert "3. 5元" not in answer
    assert "1. 5%" not in answer
    assert "以上信息仅供参考，如有疑问建议联系人工客服确认" in answer
    assert "客服政策_v1.1.md" in answer
    assert "退款常见问题.md" in answer
    assert "相关度" not in answer
    assert "[E3]" not in answer
    assert "[已过滤]" not in answer
    assert "参考来源" not in answer
    assert "ce62969443" not in answer


def test_knowledge_answer_starts_numbered_list_after_intro_colon():
    answer = _assemble_answer(
        {},
        {
            "expert": "knowledge",
            "response_draft": (
                "手续费说明：1.5%，最低费用3.5元。"
                "根据资料，**没有**固定等待时限承诺： 1.系统未登记固定响应时限。"
                "[E2]2.不要向客户承诺具体等待时间。[E1]"
                "3.以页面显示的排队状态为准。"
            ),
            "evidence": [{"source_file": "客服时限说明.md"}],
        },
        "ai_active",
        {},
    )

    assert "**手续费说明：** 1.5%，最低费用3.5元。" in answer
    assert "固定等待时限承诺：\n1. 系统未登记固定响应时限。" in answer
    assert "\n2. 不要向客户承诺具体等待时间。" in answer
    assert "\n3. 以页面显示的排队状态为准。" in answer
