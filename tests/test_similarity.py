import json
from pathlib import Path

import pytest

from online_school.similarity.experiment import metrics
from online_school.similarity.features import ast_shape, extract_features, jaccard
from online_school.similarity.models import SimilarityConfig, SubmissionRecord
from online_school.similarity.service import SimilarityService
from online_school.similarity.stream import read_validate, validate_record

ROOT = Path(__file__).resolve().parents[1]


def record(sid, student, code, assignment="a", family="f", templates=(), version=1):
    return SubmissionRecord(sid, student, assignment, code, family, version, tuple(templates))


def test_identical_code_has_maximum_score():
    code = "def solve(x):\n    return x + 1\n"
    service = SimilarityService([record("a", "u1", code), record("b", "u2", code)])
    assert service.compare("a", "b").score == 1.0


def test_renamed_identifiers_are_normalized():
    a = record(
        "a",
        "u1",
        "def solve(items):\n    total = 0\n    for value in items:\n        total += value\n    return total\n",
    )
    b = record(
        "b",
        "u2",
        "def calculate(data):\n    answer = 0\n    for item in data:\n        answer += item\n    return answer\n",
    )
    service = SimilarityService([a, b])
    assert service.compare("a", "b").score is not None
    assert service.compare("a", "b").score > 0.5


def test_ast_shape_normalizes_identifiers_and_literals():
    left = ast_shape("def solve(items):\n    return items + 1\n")
    right = ast_shape("def calculate(values):\n    return values + 99\n")
    assert left == right


def test_empty_features_are_unknown():
    assert jaccard(frozenset(), frozenset()) is None
    service = SimilarityService([record("a", "u1", ""), record("b", "u2", "")])
    result = service.compare("a", "b")
    assert result.score is None and result.status == "insufficient_data"


def test_empty_code_is_valid_in_stream():
    item = validate_record(
        {
            "submission_id": "a",
            "student_id": "u1",
            "assignment_id": "a",
            "code": "",
            "family_id": "f",
        }
    )
    assert item.code == ""


def test_syntax_error_is_reported_and_token_method_survives():
    features = extract_features(record("a", "u1", "def broken(:\n pass\n"))
    assert features.error is not None
    service = SimilarityService(
        [
            record("a", "u1", "def broken(:\n pass\n"),
            record("b", "u2", "def broken(:\n pass\n"),
        ]
    )
    assert service.compare("a", "b").score is not None
    ast_service = SimilarityService(
        [
            record("a", "u1", "def broken(:\n pass\n"),
            record("b", "u2", "def broken(:\n pass\n"),
        ],
        SimilarityConfig(method="ast"),
    )
    assert ast_service.compare("a", "b").score is None


def test_self_match_and_different_assignment_are_excluded():
    service = SimilarityService([record("a", "u1", "print(1)", "a"), record("b", "u2", "print(1)", "b")])
    assert service.compare("a", "a").score is None
    assert service.compare("a", "b").score is None
    assert service.top_k("a") == []


def test_versions_of_same_student_not_candidates():
    service = SimilarityService(
        [
            record("a", "u1", "print(1)"),
            record("b", "u1", "print(2)", version=2),
            record("c", "u2", "print(1)"),
        ]
    )
    assert [x.submission_id for x in service.candidates("a")] == ["c"]
    assert [x.submission_id for x in service.versions_of_student("a")] == ["b"]


def test_indexed_candidates_are_subset_of_full_candidates():
    data = [record(str(i), f"u{i}", f"def f(x):\n    return x + {i}\n") for i in range(12)]
    service = SimilarityService(data)
    indexed = {x.submission_id for x in service.candidates("0", True)}
    full = {x.submission_id for x in service.candidates("0", False)}
    assert indexed <= full


def test_top_k_excludes_self_and_is_sorted():
    code = "def f(x):\n    return x + 1\n"
    service = SimilarityService(
        [
            record("a", "u1", code),
            record("b", "u2", code),
            record("c", "u3", "def g(y):\n    return y * 3\n"),
        ]
    )
    results = service.top_k("a", 2, use_index=False)
    assert all(x.right_id != "a" for x in results)
    assert [x.score for x in results] == sorted([x.score for x in results], reverse=True)


def test_template_match_is_separate_from_other_evidence():
    template = "# shared header"
    left = record(
        "a",
        "u1",
        f"{template}\ndef solve(x):\n    return x + 1\n",
        templates=(template,),
    )
    right = record(
        "b",
        "u2",
        f"{template}\ndef solve(x):\n    return x + 1\n",
        templates=(template,),
    )
    result = SimilarityService([left, right]).compare("a", "b")
    assert result.template_matches == 1
    assert any(item.kind == "allowed-template" for item in result.evidence)
    assert any(item.kind == "token-line" for item in result.evidence)


def test_template_only_match_does_not_require_review():
    template = "# shared header"
    left = record("a", "u1", f"{template}\nx = 1\n", templates=(template,))
    right = record(
        "b",
        "u2",
        f"{template}\ndef solve(value):\n    return value * 2\n",
        templates=(template,),
    )
    result = SimilarityService([left, right]).compare("a", "b")
    assert result.template_matches == 1
    assert result.template_only is True
    assert result.review_required is False


def test_evidence_lines_exist_in_both_sources():
    code = "def f(x):\n    return x + 1\n"
    result = SimilarityService(
        [record("a", "u1", code), record("b", "u2", code)]
    ).compare("a", "b")
    left_lines = code.splitlines()
    right_lines = code.splitlines()
    for item in result.evidence:
        assert 1 <= item.left_start <= item.left_end <= len(left_lines)
        assert 1 <= item.right_start <= item.right_end <= len(right_lines)


def test_cache_invalidated_when_submission_is_updated():
    service = SimilarityService(
        [record("a", "u1", "print(1)"), record("b", "u2", "print(1)")]
    )
    before = service.compare("a", "b").score
    service.add(record("b", "u2", "x = 123\ny = 456\nz = 789"))
    after = service.compare("a", "b").score
    assert before != after


def test_config_validation():
    with pytest.raises(ValueError):
        SimilarityConfig(method="unknown")
    with pytest.raises(ValueError):
        SimilarityConfig(ngram_size=0)
    with pytest.raises(ValueError):
        SimilarityConfig(threshold=1.5)


def test_metrics_confusion_matrix():
    result = metrics([True, True, False, False], [True, False, True, False])
    assert result == {
        "tp": 1,
        "fp": 1,
        "fn": 1,
        "tn": 1,
        "precision": 0.5,
        "recall": 0.5,
        "f1": 0.5,
    }


def test_corpus_has_minimum_size_and_family_disjoint_split():
    records = list(read_validate(ROOT / "data/lab2/submissions.jsonl"))
    labels = [
        json.loads(line)
        for line in (ROOT / "data/lab2/pair_labels.jsonl").read_text().splitlines()
        if line
    ]
    assert len(records) >= 30
    assert len(labels) >= 40
    assert sum(pair["template_only"] for pair in labels) >= 5
    families = {item.submission_id: item.family_id for item in records}
    tune = {
        families[pair[key]]
        for pair in labels
        if pair["split"] == "tune"
        for key in ("left_id", "right_id")
    }
    evaluation = {
        families[pair[key]]
        for pair in labels
        if pair["split"] == "evaluation"
        for key in ("left_id", "right_id")
    }
    assert tune.isdisjoint(evaluation)


def test_jaccard_symmetry_and_range():
    left, right = frozenset({1, 2, 3}), frozenset({2, 3, 4})
    assert jaccard(left, right) == jaccard(right, left)
    assert 0 <= jaccard(left, right) <= 1
