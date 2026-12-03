from __future__ import annotations

import json
import platform
import random
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any, Iterable

from .models import SimilarityConfig, SubmissionRecord
from .service import SimilarityService
from .stream import read_validate

THRESHOLDS = tuple(index / 100 for index in range(5, 96, 5))


def load_labels(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as stream:
        labels = [json.loads(line) for line in stream if line.strip()]
    for label in labels:
        required = ("left_id", "right_id", "derivation_relation", "template_only", "split")
        missing = [key for key in required if key not in label]
        if missing:
            raise ValueError(f"Pair label is missing fields: {', '.join(missing)}")
    return labels


def metrics(y_true: Iterable[bool], y_pred: Iterable[bool]) -> dict[str, float | int]:
    truth = list(y_true)
    predicted = list(y_pred)
    tp = sum(actual and value for actual, value in zip(truth, predicted))
    fp = sum((not actual) and value for actual, value in zip(truth, predicted))
    fn = sum(actual and (not value) for actual, value in zip(truth, predicted))
    tn = len(truth) - tp - fp - fn
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def evaluate(
    records: Iterable[SubmissionRecord],
    labels: Iterable[dict[str, Any]],
    method: str,
    threshold: float,
) -> dict[str, Any]:
    service = SimilarityService(
        list(records),
        SimilarityConfig(method=method, threshold=threshold),
    )
    rows: list[dict[str, Any]] = []
    truth: list[bool] = []
    predicted: list[bool] = []
    unknown = 0
    for pair in labels:
        result = service.compare(pair["left_id"], pair["right_id"])
        rows.append(
            {
                "left_id": pair["left_id"],
                "right_id": pair["right_id"],
                "truth": pair["derivation_relation"],
                "template_only": pair["template_only"],
                "score": result.score,
                "review_required": result.review_required,
                "template_only_predicted": result.template_only,
                "status": result.status,
                "error": result.error,
            }
        )
        if result.score is None:
            unknown += 1
        else:
            truth.append(pair["derivation_relation"])
            predicted.append(result.review_required)
    return {
        "method": method,
        "threshold": threshold,
        "metrics": metrics(truth, predicted),
        "unknown_count": unknown,
        "unknown_rate": unknown / len(rows) if rows else 0.0,
        "rows": rows,
    }


def choose_threshold(
    records: Iterable[SubmissionRecord], labels: Iterable[dict[str, Any]], method: str
) -> float:
    record_list = list(records)
    label_list = list(labels)
    scored = []
    for threshold in THRESHOLDS:
        result = evaluate(record_list, label_list, method, threshold)
        scored.append((result["metrics"]["f1"], -threshold, threshold))
    return max(scored)[2]


def candidate_recall(
    service: SimilarityService, pairs: Iterable[dict[str, Any]]
) -> float | None:
    relevant = 0
    retrieved = 0
    for pair in pairs:
        if not pair["derivation_relation"]:
            continue
        relevant += 1
        indexed = {
            record.submission_id for record in service.candidates(pair["left_id"], True)
        }
        if pair["right_id"] in indexed:
            retrieved += 1
    return retrieved / relevant if relevant else None


def environment() -> dict[str, Any]:
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "implementation": platform.python_implementation(),
    }


def benchmark(
    sizes: tuple[int, ...] = (100, 1000, 5000),
    repeats: int = 3,
    seed: int = 20261025,
) -> dict[str, Any]:
    rng = random.Random(seed)
    base = [
        "def solve(x):\n    result = []\n    for item in x:\n        if item > 3:\n            result.append(item * 2)\n    return result\n",
        "def calculate(data):\n    return [value * 2 for value in data if value > 3]\n",
        "def count(words):\n    return len(words.split())\n",
    ]
    output: list[dict[str, Any]] = []
    for size in sizes:
        measurements: list[dict[str, Any]] = []
        for _ in range(repeats):
            records = [
                SubmissionRecord(
                    f"s{index}",
                    f"u{index}",
                    "bench",
                    rng.choice(base),
                    f"bf{index}",
                )
                for index in range(size)
            ]
            tracemalloc.start()
            start = time.perf_counter()
            service = SimilarityService(records, SimilarityConfig())
            build_time = time.perf_counter() - start
            target = records[0]
            full = service.candidates(target.submission_id, False)
            indexed = service.candidates(target.submission_id, True)
            start = time.perf_counter()
            for item in full:
                service.compare(target.submission_id, item.submission_id)
            full_time = time.perf_counter() - start
            service.clear_cache()
            start = time.perf_counter()
            for item in indexed:
                service.compare(target.submission_id, item.submission_id)
            indexed_time = time.perf_counter() - start
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            measurements.append(
                {
                    "wall_time_seconds": build_time + full_time + indexed_time,
                    "peak_memory_bytes": peak,
                    "build_seconds": build_time,
                    "full_scan_comparison_seconds": full_time,
                    "indexed_comparison_seconds": indexed_time,
                    "full_candidate_count": len(full),
                    "indexed_candidate_count": len(indexed),
                    "candidate_recall": (
                        len({item.submission_id for item in indexed} & {item.submission_id for item in full})
                        / len(full)
                        if full
                        else 1.0
                    ),
                    "comparison_speedup": full_time / indexed_time if indexed_time else None,
                }
            )
        output.append(
            {
                "records": size,
                "repeats": repeats,
                "median_wall_time_seconds": statistics.median(
                    item["wall_time_seconds"] for item in measurements
                ),
                "median_peak_memory_bytes": statistics.median(
                    item["peak_memory_bytes"] for item in measurements
                ),
                "median_build_seconds": statistics.median(
                    item["build_seconds"] for item in measurements
                ),
                "median_full_scan_comparison_seconds": statistics.median(
                    item["full_scan_comparison_seconds"] for item in measurements
                ),
                "median_indexed_comparison_seconds": statistics.median(
                    item["indexed_comparison_seconds"] for item in measurements
                ),
                "median_candidate_recall": statistics.median(
                    item["candidate_recall"] for item in measurements
                ),
                "median_comparison_speedup": statistics.median(
                    item["comparison_speedup"]
                    for item in measurements
                    if item["comparison_speedup"] is not None
                ),
                "runs": measurements,
            }
        )
    return {
        "seed": seed,
        "repeats": repeats,
        "sizes": list(sizes),
        "parameters": {
            "method": "token",
            "ngram_size": 3,
            "threshold": 0.55,
            "index_version": "token-index-v1",
        },
        "environment": environment(),
        "results": output,
    }
