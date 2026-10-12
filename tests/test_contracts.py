"""Contract-level checks shared by source and analyzer implementations."""
from datetime import datetime, timezone
from online_school.analyzers import LengthAnalyzer, TemplateAnalyzer
from online_school.contracts import Assignment
from online_school.domain import Submission
from online_school.sources import InMemorySubmissionSource
from online_school.config import make_context

def test_common_analyzer_contracts():
    submission=Submission("s","u","a",datetime(2026,1,1,tzinfo=timezone.utc),"line\n","code\n",False,"h")
    with InMemorySubmissionSource([submission]) as source:
        context=make_context(Assignment("a","A"),source)
        for analyzer in (LengthAnalyzer(),TemplateAnalyzer()):
            report=analyzer.analyze(submission,context)
            assert report.submission_id==submission.submission_id
            assert report.analyzer_id==analyzer.analyzer_id
            assert report.analyzer_version
