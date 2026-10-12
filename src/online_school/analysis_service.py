from __future__ import annotations
from collections.abc import Callable, Mapping
from online_school.contracts import AnalysisContext, AnalysisReport, Analyzer
from online_school.domain import Submission

AnalyzerFactory = Callable[[], Analyzer]

class AnalyzerRegistry:
    def __init__(self, factories: Mapping[str, AnalyzerFactory]) -> None:
        self._factories = dict(factories)
        if not self._factories:
            raise ValueError("Реестр анализаторов не должен быть пустым")
        if any(not key.strip() for key in self._factories):
            raise ValueError("Идентификатор анализатора не должен быть пустым")
    def create(self, analyzer_id: str) -> Analyzer:
        try:
            factory = self._factories[analyzer_id]
        except KeyError as exc:
            raise ValueError(f"Неизвестный анализатор: {analyzer_id}") from exc
        analyzer = factory()
        if analyzer.analyzer_id != analyzer_id:
            raise ValueError(f"Фабрика {analyzer_id} создала анализатор {analyzer.analyzer_id}")
        return analyzer
    @property
    def analyzer_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))

class AnalysisService:
    def __init__(self, registry: AnalyzerRegistry) -> None:
        self._registry = registry
    def analyze(self, analyzer_id: str, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        analyzer = self._registry.create(analyzer_id)
        report = analyzer.analyze(submission, context)
        validate_report(report, submission, analyzer)
        return report

def validate_report(report: AnalysisReport, submission: Submission, analyzer: Analyzer) -> None:
    if report.submission_id != submission.submission_id:
        raise ValueError("ANALYZER_INVALID_REPORT: submission_id не совпадает")
    if report.analyzer_id != analyzer.analyzer_id or report.analyzer_version != analyzer.analyzer_version:
        raise ValueError("ANALYZER_INVALID_REPORT: несовпадение идентификатора или версии анализатора")
    for item in report.evidence:
        source = submission.text if item.source == "text" else submission.code if item.source == "code" else None
        if source is None:
            raise ValueError("ANALYZER_INVALID_EVIDENCE: source должен быть text или code")
        lines = source.splitlines()
        if item.line_start < 1 or item.line_end < item.line_start or item.line_end > len(lines):
            raise ValueError("ANALYZER_INVALID_EVIDENCE: номер строки вне исходного содержимого")
        if item.line_start == item.line_end and item.excerpt != lines[item.line_start - 1]:
            raise ValueError("ANALYZER_INVALID_EVIDENCE: excerpt не совпадает с исходной строкой")
