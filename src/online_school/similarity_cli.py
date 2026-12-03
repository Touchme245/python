from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from .similarity.models import SimilarityConfig
from .similarity.service import SimilarityService
from .similarity.stream import read_validate


def main() -> None:
    parser = argparse.ArgumentParser(prog="submission-similarity")
    parser.add_argument("corpus")
    parser.add_argument("submission_id")
    parser.add_argument("--method", choices=("token", "ast"), default="token")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--threshold", type=float, default=0.55)
    parser.add_argument("--full-scan", action="store_true")
    args = parser.parse_args()
    service = SimilarityService(
        list(read_validate(args.corpus)),
        SimilarityConfig(method=args.method, threshold=args.threshold),
    )
    results = service.top_k(
        args.submission_id,
        args.top_k,
        use_index=not args.full_scan,
    )
    payload = [
        {
            "submission_id": result.right_id,
            "assignment_id": result.assignment_id,
            "method": result.method,
            "score": result.score,
            "status": result.status,
            "review_required": result.review_required,
            "template_only": result.template_only,
            "template_matches": result.template_matches,
            "evidence": [asdict(item) for item in result.evidence],
            "error": result.error,
        }
        for result in results
    ]
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
