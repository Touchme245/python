import argparse, json
from pathlib import Path
from typing import Any
from online_school.errors import SubmissionIntakeException
from online_school.repository import InMemorySubmissionRepository
from online_school.service import SubmissionIntakeService

def import_jsonl(path: Path) -> dict[str, Any]:
    repository = InMemorySubmissionRepository(); service = SubmissionIntakeService(repository)
    accepted: list[dict[str, Any]]=[]; duplicate: list[dict[str, Any]]=[]; errors: list[dict[str, Any]]=[]
    try: handle = path.open("r", encoding="utf-8")
    except OSError as exc:
        return {"accepted": accepted, "duplicate": duplicate, "errors": [{"line": 0,"code":"FILE_READ_ERROR","field":None,"message":str(exc)}]}
    with handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                errors.append({"line":line_number,"code":"EMPTY_LINE","field":None,"message":"Пустая строка не является JSONL-объектом"}); continue
            try:
                result=service.accept_json(line)
                item={"line":line_number,"submission_id":result.submission.submission_id,"student_id":result.submission.student_id,"assignment_id":result.submission.assignment_id}
                (accepted if result.status == "accepted" else duplicate).append(item)
            except SubmissionIntakeException as exc:
                errors.append({"line":line_number,**exc.error.to_dict()})
    return {"accepted":accepted,"duplicate":duplicate,"errors":errors}

def main() -> None:
    parser=argparse.ArgumentParser(description="Импорт сдач из JSONL")
    parser.add_argument("file",type=Path); args=parser.parse_args()
    print(json.dumps(import_jsonl(args.file),ensure_ascii=False,indent=2))

if __name__ == "__main__": main()
