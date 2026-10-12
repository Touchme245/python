from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from online_school.analysis_service import AnalysisService, AnalyzerRegistry
from online_school.analyzers import AiDeclarationAnalyzer, LengthAnalyzer, TemplateAnalyzer
from online_school.contracts import AnalysisContext, Assignment, SubmissionSource
from online_school.sources import InMemorySubmissionSource, JsonlSubmissionSource


@dataclass(frozen=True, slots=True)
class AppConfig:
    default_analyzer: str = "length"
    allowed_analyzers: tuple[str, ...] = ("length", "template", "ai-declaration")


def build_registry(config: AppConfig) -> AnalyzerRegistry:
    factories = {
        "length": LengthAnalyzer,
        "template": TemplateAnalyzer,
        "ai-declaration": AiDeclarationAnalyzer,
    }
    if not config.allowed_analyzers:
        raise ValueError("Некорректная конфигурация: список анализаторов не должен быть пустым")
    if len(set(config.allowed_analyzers)) != len(config.allowed_analyzers):
        raise ValueError("Некорректная конфигурация: идентификаторы анализаторов дублируются")
    unknown = set(config.allowed_analyzers) - factories.keys()
    if unknown:
        raise ValueError(f"Некорректная конфигурация: неизвестные анализаторы {sorted(unknown)}")
    if config.default_analyzer not in config.allowed_analyzers:
        raise ValueError("Некорректная конфигурация: default_analyzer должен быть разрешён")
    return AnalyzerRegistry({key: factories[key] for key in config.allowed_analyzers})


@dataclass(frozen=True, slots=True)
class Application:
    config: AppConfig
    registry: AnalyzerRegistry
    analysis_service: AnalysisService


def build_application(config: AppConfig | None = None) -> Application:
    selected = config if config is not None else AppConfig()
    registry = build_registry(selected)
    return Application(selected, registry, AnalysisService(registry))


def load_assignment(path: str | Path, assignment_id: str) -> Assignment:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = payload if isinstance(payload, list) else payload.get("assignments", [])
    if not isinstance(rows, list):
        raise ValueError("Некорректный файл заданий: ожидался список assignments")
    for row in rows:
        if isinstance(row, dict) and row.get("assignment_id") == assignment_id:
            requirements = row.get("requirements", ())
            templates = row.get("allowed_templates", ())
            if not isinstance(requirements, list) or not all(isinstance(x, str) for x in requirements):
                raise ValueError("Некорректная конфигурация задания: requirements должен быть списком строк")
            if not isinstance(templates, list) or not all(isinstance(x, str) for x in templates):
                raise ValueError("Некорректная конфигурация задания: allowed_templates должен быть списком строк")
            title = row.get("title", assignment_id)
            if not isinstance(title, str) or not title.strip():
                raise ValueError("Некорректная конфигурация задания: title должен быть непустой строкой")
            return Assignment(assignment_id, title, tuple(requirements), tuple(templates))
    raise ValueError(f"Задание не найдено: {assignment_id}")


def make_context(assignment: Assignment, source: SubmissionSource) -> AnalysisContext:
    return AnalysisContext(assignment=assignment, submission_source=source)
