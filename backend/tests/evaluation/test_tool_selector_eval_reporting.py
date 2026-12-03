from backend.evaluation.run_tool_selector_eval import summarize


def test_summary_reports_selector_usage_without_claiming_billed_calls():
    results = [
        {
            "category": "positive",
            "source": "fc",
            "select_ok": True,
            "params_ok": True,
            "selector_invocation_attempts": 2,
            "selector_reported_total_tokens": 220,
            "selector_usage_complete": True,
        },
        {
            "category": "positive",
            "source": "clarify",
            "select_ok": False,
            "params_ok": None,
            "selector_invocation_attempts": 1,
            "selector_reported_total_tokens": 50,
            "selector_usage_complete": False,
        },
        {
            "category": "no_match",
            "source": "passthrough",
            "select_ok": True,
            "no_match_ok": True,
            "selector_invocation_attempts": None,
            "selector_reported_total_tokens": None,
            "selector_usage_complete": None,
        },
        {
            "error": "selector failed before returning state",
            "selector_invocation_attempts": None,
            "selector_reported_total_tokens": None,
            "selector_usage_complete": None,
        },
    ]

    summary = summarize(results)

    assert summary["candidate_source"] == "fixed_dataset_snapshot"
    assert summary["selector_usage"] == {
        "invocation_attempts": 3,
        "provider_reported_total_tokens": 270,
        "cases_with_complete_usage": 1,
        "cases_with_incomplete_usage": 1,
        "cases_without_usage_observation": 2,
    }
