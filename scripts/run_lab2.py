from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from online_school.similarity.experiment import (
    benchmark,
    candidate_recall,
    choose_threshold,
    environment,
    evaluate,
    load_labels,
)
from online_school.similarity.models import SimilarityConfig
from online_school.similarity.service import SimilarityService
from online_school.similarity.stream import read_validate


def main() -> None:
    records = list(read_validate(ROOT / "data/lab2/submissions.jsonl"))
    labels = load_labels(ROOT / "data/lab2/pair_labels.jsonl")
    tuning = [item for item in labels if item["split"] == "tune"]
    evaluation = [item for item in labels if item["split"] == "evaluation"]
    report = {
        "environment": environment(),
        "seed": 20261025,
        "records": len(records),
        "labeled_pairs": len(labels),
        "tune_pairs": len(tuning),
        "evaluation_pairs": len(evaluation),
        "family_split": {
            "tune": ["fam-a", "fam-b", "fam-c"],
            "evaluation": ["fam-d", "fam-e", "fam-f"],
        },
        "methods": {},
    }
    for method in ("token", "ast"):
        threshold = choose_threshold(records, tuning, method)
        report["methods"][method] = {
            "selected_threshold": threshold,
            "tuning": evaluate(records, tuning, method, threshold),
            "evaluation": evaluate(records, evaluation, method, threshold),
        }
    token_config = SimilarityConfig(
        method="token",
        threshold=report["methods"]["token"]["selected_threshold"],
    )
    token_service = SimilarityService(records, token_config)
    report["candidate_index"] = {
        "version": token_config.index_version,
        "description": "assignment_id + token 3-gram -> submission IDs",
        "candidate_recall": candidate_recall(token_service, evaluation),
    }
    report["benchmark"] = benchmark()
    output = ROOT / "reports/lab2_experiment.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "records": report["records"],
                "labels": report["labeled_pairs"],
                "methods": {
                    method: {
                        "threshold": data["selected_threshold"],
                        "evaluation": data["evaluation"]["metrics"],
                        "unknown_rate": data["evaluation"]["unknown_rate"],
                    }
                    for method, data in report["methods"].items()
                },
                "candidate_recall": report["candidate_index"]["candidate_recall"],
                "benchmark": [
                    {
                        "records": item["records"],
                        "median_wall_time_seconds": item["median_wall_time_seconds"],
                        "median_peak_memory_bytes": item["median_peak_memory_bytes"],
                    }
                    for item in report["benchmark"]["results"]
                ],
                "report": str(output.relative_to(ROOT)),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
