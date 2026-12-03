from __future__ import annotations

import json
from collections import defaultdict
from hashlib import sha256
from typing import Any

from .features import CodeFeatures, extract_features, jaccard
from .models import Evidence, SimilarityConfig, SimilarityResult, SubmissionRecord


class SimilarityService:
    def __init__(
        self,
        records: tuple[SubmissionRecord, ...] | list[SubmissionRecord] | None = None,
        config: SimilarityConfig | None = None,
    ) -> None:
        self.config = config or SimilarityConfig()
        self.records: dict[str, SubmissionRecord] = {}
        self.features: dict[str, CodeFeatures] = {}
        self._cache: dict[tuple[Any, ...], SimilarityResult] = {}
        self._index: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.index_version = self.config.index_version
        for record in records or ():
            self.add(record)

    def _fingerprint(self, record: SubmissionRecord) -> str:
        payload = json.dumps(
            {
                "code": record.code,
                "templates": record.template_lines,
                "config": self.config.cache_key(),
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return sha256(payload.encode("utf-8")).hexdigest()

    def add(self, record: SubmissionRecord) -> None:
        old = self.records.get(record.submission_id)
        if old is not None:
            old_features = self.features[record.submission_id]
            for gram in old_features.ngrams:
                self._index[(old.assignment_id, gram)].discard(record.submission_id)
            self._cache = {
                key: value
                for key, value in self._cache.items()
                if record.submission_id not in key[:2]
            }
        self.records[record.submission_id] = record
        features = extract_features(record, self.config.ngram_size)
        self.features[record.submission_id] = features
        for gram in features.ngrams:
            self._index[(record.assignment_id, gram)].add(record.submission_id)

    def clear_cache(self) -> None:
        self._cache.clear()

    def candidates(self, submission_id: str, use_index: bool = True) -> list[SubmissionRecord]:
        target = self.records[submission_id]
        if use_index:
            ids: set[str] = set()
            for gram in self.features[submission_id].ngrams:
                ids.update(self._index.get((target.assignment_id, gram), set()))
        else:
            ids = {
                record.submission_id
                for record in self.records.values()
                if record.assignment_id == target.assignment_id
            }
        ids.discard(submission_id)
        return [
            self.records[item]
            for item in sorted(ids)
            if self.records[item].student_id != target.student_id
        ]

    def versions_of_student(self, submission_id: str) -> list[SubmissionRecord]:
        target = self.records[submission_id]
        return [
            record
            for record in sorted(self.records.values(), key=lambda item: item.submission_id)
            if record.submission_id != submission_id
            and record.assignment_id == target.assignment_id
            and record.student_id == target.student_id
        ]

    def compare(self, left_id: str, right_id: str) -> SimilarityResult:
        left = self.records[left_id]
        right = self.records[right_id]
        if left_id == right_id:
            return SimilarityResult(
                left_id,
                right_id,
                left.assignment_id,
                self.config.method,
                None,
                "insufficient_data",
                False,
                error="self-match excluded",
            )
        if left.assignment_id != right.assignment_id:
            return SimilarityResult(
                left_id,
                right_id,
                left.assignment_id,
                self.config.method,
                None,
                "insufficient_data",
                False,
                error="different assignments",
            )
        if left.student_id == right.student_id:
            return SimilarityResult(
                left_id,
                right_id,
                left.assignment_id,
                self.config.method,
                None,
                "insufficient_data",
                False,
                error="same student versions are reported separately",
            )
        key = (
            tuple(sorted((left_id, right_id)))
            + (self._fingerprint(left), self._fingerprint(right), self.config.cache_key())
        )
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        left_features = self.features[left_id]
        right_features = self.features[right_id]
        if self.config.method == "ast":
            if left_features.ast_shape is None or right_features.ast_shape is None:
                score = None
            else:
                score = jaccard(left_features.ast_ngrams, right_features.ast_ngrams)
        else:
            score = jaccard(left_features.ngrams, right_features.ngrams)

        token_evidence = self._token_evidence(left_features, right_features)
        template_evidence, template_matches = self._template_evidence(left, right)
        template_only = template_matches > 0 and (
            score is None or score < self.config.threshold
        )
        if score is None:
            status = "insufficient_data"
            review = False
        else:
            status = "scored"
            review = score >= self.config.threshold and not template_only
        error = left_features.error or right_features.error
        if self.config.method == "ast" and score is None and error is None:
            error = "AST unavailable"
        result = SimilarityResult(
            left_id,
            right_id,
            left.assignment_id,
            self.config.method,
            score,
            status,
            review,
            template_evidence + token_evidence,
            template_matches,
            template_only,
            error,
        )
        self._cache[key] = result
        return result

    def _token_evidence(
        self, left: CodeFeatures, right: CodeFeatures
    ) -> tuple[Evidence, ...]:
        left_by_token: dict[str, list[int]] = defaultdict(list)
        right_by_token: dict[str, list[int]] = defaultdict(list)
        for token, line in left.tokens:
            left_by_token[token].append(line)
        for token, line in right.tokens:
            right_by_token[token].append(line)
        evidence: list[Evidence] = []
        seen: set[tuple[int, int]] = set()
        for token in sorted(set(left_by_token) & set(right_by_token)):
            for left_line in left_by_token[token]:
                for right_line in right_by_token[token]:
                    pair = (left_line, right_line)
                    if pair in seen:
                        continue
                    seen.add(pair)
                    evidence.append(
                        Evidence(
                            left_line,
                            left_line,
                            right_line,
                            right_line,
                            "token-line",
                            f"Совпадающий нормализованный токен: {token}",
                        )
                    )
                    if len(evidence) >= 20:
                        return tuple(evidence)
        return tuple(evidence)

    def _template_evidence(
        self, left: SubmissionRecord, right: SubmissionRecord
    ) -> tuple[tuple[Evidence, ...], int]:
        left_lines: dict[str, int] = {}
        right_lines: dict[str, int] = {}
        for line_number, line in enumerate(left.code.splitlines(), 1):
            left_lines.setdefault(line.strip(), line_number)
        for line_number, line in enumerate(right.code.splitlines(), 1):
            right_lines.setdefault(line.strip(), line_number)
        left_templates = {line.strip() for line in left.template_lines if line.strip()}
        right_templates = {line.strip() for line in right.template_lines if line.strip()}
        shared = sorted(left_templates & right_templates)
        evidence: list[Evidence] = []
        for line in shared:
            left_line = left_lines.get(line)
            right_line = right_lines.get(line)
            if left_line is None or right_line is None:
                continue
            evidence.append(
                Evidence(
                    left_line,
                    left_line,
                    right_line,
                    right_line,
                    "allowed-template",
                    "Совпадающая строка разрешённого шаблона",
                )
            )
        return tuple(evidence), len(shared)

    def top_k(
        self, submission_id: str, k: int = 5, use_index: bool = True
    ) -> list[SimilarityResult]:
        if k < 1:
            raise ValueError("k must be positive")
        results = [
            self.compare(submission_id, item.submission_id)
            for item in self.candidates(submission_id, use_index)
        ]
        scored = [item for item in results if item.score is not None]
        return sorted(scored, key=lambda item: (-item.score, item.right_id))[:k]
