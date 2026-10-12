
import argparse, json
from pathlib import Path
from online_school.config import AppConfig, build_application, load_assignment, make_context
from online_school.sources import JsonlSubmissionSource

def main() -> None:
    parser=argparse.ArgumentParser(description="Запуск анализатора над JSONL")
    parser.add_argument("file",type=Path); parser.add_argument("--assignment",default="lab-01")
    parser.add_argument("--assignments",type=Path,default=Path("data/assignments.json"))
    parser.add_argument("--analyzer",default="length",choices=("length","template","ai-declaration"))
    args=parser.parse_args()
    app=build_application(AppConfig(default_analyzer=args.analyzer))
    assignment=load_assignment(args.assignments,args.assignment)
    with JsonlSubmissionSource(args.file) as source:
        context=make_context(assignment,source)
        reports=[]
        for submission in source.iter_submissions():
            reports.append(app.analysis_service.analyze(args.analyzer,submission,context))
    print(json.dumps([{"submission_id":r.submission_id,"analyzer_id":r.analyzer_id,"analyzer_version":r.analyzer_version,"rubric_feedback":r.rubric_feedback,"score":r.score,"similarity":r.similarity,"evidence":[{"source":e.source,"line_start":e.line_start,"line_end":e.line_end,"excerpt":e.excerpt,"explanation":e.explanation} for e in r.evidence],"metadata":r.metadata} for r in reports],ensure_ascii=False,indent=2))

if __name__ == "__main__": main()
