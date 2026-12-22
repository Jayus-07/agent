from backend.evaluation_v2.repositories.candidates import (
    _requires_independent_candidate_reviewer,
)


def test_high_risk_in_verified_expected_requires_an_independent_reviewer():
    assert _requires_independent_candidate_reviewer(
        "user:alice", "user:alice", {"source": "import"}, {"risk_level": "high"},
    )


def test_critical_metadata_risk_requires_an_independent_reviewer():
    assert _requires_independent_candidate_reviewer(
        "user:alice", "user:alice", {"risk_level": "critical"}, {"risk_level": "low"},
    )


def test_another_reviewer_can_approve_a_high_risk_candidate():
    assert not _requires_independent_candidate_reviewer(
        "user:alice", "user:bob", {"risk_level": "high"}, {"risk_level": "high"},
    )


def test_creator_can_review_a_candidate_without_elevated_risk():
    assert not _requires_independent_candidate_reviewer(
        "user:alice", "user:alice", {"risk_level": "low"}, {"risk_level": "low"},
    )
