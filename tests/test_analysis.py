import json
from dataclasses import replace
from datetime import datetime, timezone
import pytest
from online_school.analysis_service import AnalysisService, AnalyzerRegistry
from online_school.analyzers import LengthAnalyzer, TemplateAnalyzer, AiDeclarationAnalyzer
from online_school.config import AppConfig, build_application, make_context
from online_school.contracts import Assignment, AnalysisReport, Evidence
from online_school.domain import Submission
from online_school.sources import InMemorySubmissionSource, JsonlSubmissionSource

@pytest.fixture
def submission():
    return Submission("sub-a", "stu-a", "lab-01", datetime(2026,10,12,tzinfo=timezone.utc),
                      "first line\n\n# TODO: implement\n  ", "def main():\n    return 1\n", False, "hash")

@pytest.fixture
def context():
    return make_context(Assignment("lab-01", "Lab", ("Write code",), ("# TODO: implement", "def main():")), InMemorySubmissionSource([]))

def test_length_analyzer_counts_nonempty_lines_and_no_score(submission, context):
    report=LengthAnalyzer().analyze(submission,context)
    assert report.score is None
    assert report.metadata["text_nonempty_lines"] == 2
    assert report.metadata["code_nonempty_lines"] == 2
    assert all(1 <= item.line_start <= len((submission.text if item.source == "text" else submission.code).splitlines()) for item in report.evidence)

def test_template_analyzer_exact_match_and_explains_allowed(submission,context):
    report=TemplateAnalyzer().analyze(submission,context)
    assert report.similarity == 1.0
    assert [(e.source,e.line_start) for e in report.evidence] == [("text",3),("code",1)]
    assert all("разреш" in e.explanation for e in report.evidence)

def test_no_template_match_returns_zero(submission):
    ctx=make_context(Assignment("lab-01","Lab",allowed_templates=("not this",)),InMemorySubmissionSource([]))
    assert TemplateAnalyzer().analyze(submission,ctx).similarity == 0.0

def test_both_sources_share_context_manager_contract(submission,tmp_path):
    path=tmp_path/"source.jsonl"
    path.write_text(json.dumps({"submission_id":submission.submission_id,"student_id":submission.student_id,
      "assignment_id":submission.assignment_id,"submitted_at":submission.submitted_at.isoformat(),"text":submission.text,
      "code":submission.code,"ai_declaration":submission.ai_declaration,"content_hash":submission.content_hash})+"\n",encoding="utf-8")
    for source in (InMemorySubmissionSource([submission]),JsonlSubmissionSource(path)):
        with source:
            loaded=list(source.iter_submissions())
            assert len(loaded)==1
            assert LengthAnalyzer().analyze(loaded[0],make_context(Assignment("lab-01","Lab"),source)).analyzer_id=="length"
            assert TemplateAnalyzer().analyze(loaded[0],make_context(Assignment("lab-01","Lab",allowed_templates=("# TODO: implement",)),source)).analyzer_id=="template"

def test_jsonl_source_closes_on_early_break(tmp_path):
    path=tmp_path/"source.jsonl"
    row={"submission_id":"s","student_id":"u","assignment_id":"a","submitted_at":"2026-10-12T00:00:00+00:00","text":"x","code":"y","ai_declaration":False}
    path.write_text(json.dumps(row)+"\n"+json.dumps({**row,"submission_id":"s2"})+"\n",encoding="utf-8")
    source=JsonlSubmissionSource(path)
    with source:
        for _submission in source.iter_submissions():
            break
    assert source._file is None

def test_jsonl_source_closes_on_exception(tmp_path):
    path=tmp_path/"source.jsonl"; path.write_text("not-json\n",encoding="utf-8")
    source=JsonlSubmissionSource(path)
    with pytest.raises(ValueError):
        with source:
            list(source.iter_submissions())
    assert source._file is None

def test_evidence_out_of_range_is_rejected(submission,context):
    class BadAnalyzer:
        analyzer_id="bad"; analyzer_version="1"
        def analyze(self, submission, context):
            return AnalysisReport(submission.submission_id,"bad","1",evidence=(Evidence("text",1,99,"bad"),))
    service=AnalysisService(AnalyzerRegistry({"bad":BadAnalyzer}))
    with pytest.raises(ValueError,match="ANALYZER_INVALID_EVIDENCE"):
        service.analyze("bad",submission,context)

def test_analysis_does_not_mutate_submission(submission,context):
    before=replace(submission)
    LengthAnalyzer().analyze(submission,context); TemplateAnalyzer().analyze(submission,context)
    assert submission == before

def test_third_analyzer_is_registered_without_service_branching(submission,context):
    registry=AnalyzerRegistry({"length":LengthAnalyzer,"template":TemplateAnalyzer,"ai-declaration":AiDeclarationAnalyzer})
    service=AnalysisService(registry)
    declared=replace(submission,ai_declaration={"used":True,"declaration":"Used for brainstorming"})
    report=service.analyze("ai-declaration",declared,context)
    assert report.analyzer_id=="ai-declaration"
    assert report.metadata["declaration_present"] is True

def test_ai_analyzer_reports_missing_declaration_when_used(submission,context):
    report=AiDeclarationAnalyzer().analyze(replace(submission,ai_declaration={"used":True,"declaration":"  "}),context)
    assert "отсутствует" in report.rubric_feedback[0]

def test_config_fails_fast_before_first_request():
    with pytest.raises(ValueError, match="default_analyzer"):
        build_application(AppConfig(default_analyzer="unknown"))
    with pytest.raises(ValueError, match="неизвестные анализаторы"):
        build_application(AppConfig(allowed_analyzers=("length", "not-registered")))
    with pytest.raises(ValueError, match="дублируются"):
        build_application(AppConfig(allowed_analyzers=("length", "length")))
    app = build_application(AppConfig())
    assert set(app.registry.analyzer_ids) == {"length", "template", "ai-declaration"}

def test_registry_does_not_require_inheritance():
    class PlugIn:
        analyzer_id="plug"; analyzer_version="1"
        def analyze(self,submission,context):
            return AnalysisReport(submission.submission_id,"plug","1")
    assert AnalysisService(AnalyzerRegistry({"plug":PlugIn})).analyze("plug",Submission("s","u","a",datetime.now(timezone.utc),"","",False,""),make_context(Assignment("a","A"),InMemorySubmissionSource([]))).analyzer_id=="plug"


def test_analyzer_runtime_error_propagates_without_corrupting_submission(submission, context):
    before = replace(submission)
    class ExplodingAnalyzer:
        analyzer_id = "exploding"; analyzer_version = "1"
        def analyze(self, submission, context):
            raise RuntimeError("analyzer failed")
    service = AnalysisService(AnalyzerRegistry({"exploding": ExplodingAnalyzer}))
    with pytest.raises(RuntimeError, match="analyzer failed"):
        service.analyze("exploding", submission, context)
    assert submission == before

def test_invalid_analyzer_report_version_is_rejected(submission, context):
    class WrongVersionAnalyzer:
        analyzer_id = "wrong-version"; analyzer_version = "2"
        def analyze(self, submission, context):
            return AnalysisReport(submission.submission_id, "wrong-version", "1")
    service = AnalysisService(AnalyzerRegistry({"wrong-version": WrongVersionAnalyzer}))
    with pytest.raises(ValueError, match="ANALYZER_INVALID_REPORT"):
        service.analyze("wrong-version", submission, context)


@pytest.mark.parametrize("raw, message", [
    ("{broken json", "строке 1"),
    (json.dumps({"submission_id": 42, "student_id": "u", "assignment_id": "a",
                 "submitted_at": "2026-10-12T00:00:00+00:00", "text": "x", "code": "y",
                 "ai_declaration": False}), "строке 1"),
    (json.dumps(["not", "an", "object"]), "строке 1"),
])
def test_jsonl_source_rejects_malformed_json_and_invalid_types(tmp_path, raw, message):
    path = tmp_path / "invalid.jsonl"
    path.write_text(raw + "\n", encoding="utf-8")
    source = JsonlSubmissionSource(path)
    with pytest.raises(ValueError, match=message):
        with source:
            list(source.iter_submissions())
    assert source._file is None


def test_context_exposes_assignment_and_replaceable_source(submission):
    replacement = InMemorySubmissionSource([submission])
    assignment = Assignment("lab-01", "Lab", ("requirement",))
    with replacement:
        context = make_context(assignment, replacement)
        assert context.assignment is assignment
        assert list(context.submission_source.iter_submissions()) == [submission]
