from __future__ import annotations
from online_school.contracts import AnalysisContext, AnalysisReport, Evidence
from online_school.domain import Submission

class LengthAnalyzer:
    analyzer_id = "length"
    analyzer_version = "1.0.0"
    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        text_lines = [(i, line) for i, line in enumerate(submission.text.splitlines(), 1) if line.strip()]
        code_lines = [(i, line) for i, line in enumerate(submission.code.splitlines(), 1) if line.strip()]
        feedback = (
            f"Текст: {len(text_lines)} непустых строк.",
            f"Код: {len(code_lines)} непустых строк.",
            "Количество строк является справочной метрикой; оценка не выставлялась.",
        )
        evidence = tuple(
            [Evidence("text", i, i, line, "Непустая строка текста") for i, line in text_lines]
            + [Evidence("code", i, i, line, "Непустая строка кода") for i, line in code_lines]
        )
        return AnalysisReport(submission.submission_id, self.analyzer_id, self.analyzer_version,
                              rubric_feedback=feedback, score=None, evidence=evidence,
                              metadata={"text_nonempty_lines": len(text_lines), "code_nonempty_lines": len(code_lines)})

class TemplateAnalyzer:
    analyzer_id = "template"
    analyzer_version = "1.0.0"
    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        evidence: list[Evidence] = []
        sources = (("text", submission.text), ("code", submission.code))
        templates = set(context.assignment.allowed_templates)
        for source_name, content in sources:
            for line_number, line in enumerate(content.splitlines(), 1):
                if line in templates:
                    evidence.append(Evidence(source_name, line_number, line_number, line,
                                             "Точное совпадение с разрешённым шаблоном; совпадение допустимо."))
        feedback = ("Обнаружено совпадение с разрешённым шаблоном; само по себе оно не является нарушением.",) if evidence else ("Точных совпадений с разрешёнными шаблонами не найдено.",)
        return AnalysisReport(submission.submission_id, self.analyzer_id, self.analyzer_version,
                              rubric_feedback=feedback, similarity=1.0 if evidence else 0.0,
                              evidence=tuple(evidence), metadata={"allowed_template_matches": len(evidence)})

class AiDeclarationAnalyzer:
    analyzer_id = "ai-declaration"
    analyzer_version = "1.0.0"
    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        declaration = submission.ai_declaration
        used = False
        text = ""
        if isinstance(declaration, dict):
            used = declaration.get("used") is True
            raw_text = declaration.get("declaration", "")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
        elif declaration is True:
            used = True
        issues = used and not text
        feedback = (("AI отмечен как использованный, но декларация отсутствует или пуста.",) if issues
                    else ("AI-декларация заполнена." if used else "AI-декларация указывает, что AI не использовался.",))
        return AnalysisReport(submission.submission_id, self.analyzer_id, self.analyzer_version,
                              rubric_feedback=feedback, score=None,
                              metadata={"used": used, "declaration_present": bool(text)})
