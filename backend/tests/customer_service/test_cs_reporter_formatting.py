from backend.customer_service.reporter import _assemble_answer


def test_knowledge_answer_hides_rag_metadata_and_shows_readable_sources():
    answer = _assemble_answer(
        {},
        {
            "expert": "knowledge",
            "response_draft": (
                "1.没有固定响应时限。[E3]2.客服系统未登记固定服务时长。"
                "[E2]3.政策要求不要承诺具体时限。[E4]推荐答复口径："
                "以页面显示的排队状态为准。\n\n---\n\n"
                "### 参考文献\n\n"
                "2. **客服政策_v1.1.md** (制度规范) — 相关度: 0.93 [已过滤]\n"
                "3. **退款常见问题.md** (FAQ) — 相关度: 0.84 [已过滤]\n\n"
                "---\n参考来源:\n1. ce62969443"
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
    assert "客服政策_v1.1.md" in answer
    assert "退款常见问题.md" in answer
    assert "相关度" not in answer
    assert "[E3]" not in answer
    assert "[已过滤]" not in answer
    assert "参考来源" not in answer
    assert "ce62969443" not in answer
