# Online School Submissions — лабораторная 1, Backend

Реализация этапов А и Б на Python: приём и валидация сдач, заменяемые источники данных и синхронные анализаторы. Проект не запускает код студентов и не использует модели ИИ.

## Требования и установка

Python 3.11+, Pydantic 2.x. Для тестов используется pytest.

```bash
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# cmd.exe: .venv\\Scripts\\activate.bat
# Linux/macOS: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Воспроизводимая проверка и запуск

```bash
python -m pytest -v
submission-import data/submissions.jsonl
submission-analyze data/submissions.jsonl --analyzer length
submission-analyze data/submissions.jsonl --analyzer template
submission-analyze data/submissions.jsonl --analyzer ai-declaration
```

`submission-import` проходит через сервис приёма этапа А и печатает успешные импорты, дубликаты и ошибки с номерами строк. `submission-analyze` запускает выбранный синхронный анализатор над JSONL-экспортом доменных объектов. Пример данных находится в `data/submissions.jsonl`.

## Архитектура

- `schemas.py` — входная Pydantic-модель и проверка внешних данных.
- `domain.py` — доменная модель `Submission`, независимая от Pydantic и транспорта.
- `service.py`, `repository.py` — сервис приёма и in-memory репозиторий.
- `contracts.py` — контракты `Analyzer`, `AnalysisContext`, `Assignment`, `AnalysisReport`, `Evidence` и `SubmissionSource`.
- `sources.py` — JSONL- и in-memory адаптеры источника.
- `analyzers.py` — `LengthAnalyzer`, `TemplateAnalyzer` и дополнительный `AiDeclarationAnalyzer`.
- `analysis_service.py` — явный реестр фабрик, запуск анализатора и runtime-проверка отчёта.
- `config.py` — composition root: создание зависимостей и проверка конфигурации до обработки первой сдачи.

## Контракт и анализаторы

Контракт синхронный: `analyze(submission, context) -> AnalysisReport`. В отчёте обязательны `analyzer_id` и `analyzer_version`. `LengthAnalyzer` считает непустые строки текста и кода, выдаёт пояснение в `rubric_feedback` и устанавливает `score=None`. `TemplateAnalyzer` ищет точные строки из `Assignment.allowed_templates`, выставляет `similarity` и явно поясняет, что разрешённое совпадение допустимо. `Evidence` указывает номера строк в исходном тексте или коде, нумерация начинается с 1.

`AiDeclarationAnalyzer` включён только как требуемый для защиты третий анализатор: если `used=true`, он проверяет, что декларация непустая. Он не вызывает модель и не относится к траектории AI/MLOps. Он добавляется через реестр фабрик, центральный `AnalysisService` не меняется.

## Protocol и наследование

`Protocol` задаёт структурный контракт: объект подходит, если предоставляет требуемые методы и атрибуты, даже если он не наследуется от общего базового класса. Наследование задаёт явную связь с базовым классом и может использоваться для совместной реализации. Для Backend структурный протокол позволяет подменить JSONL-источник in-memory реализацией в тестах без изменения сервиса.

## Валидация, ошибки и ресурсы

Pydantic валидирует поля внешнего ввода, типы, неизвестные поля и timestamp. Сервис приёма проверяет повторное использование `submission_id`: одинаковое содержимое считается дубликатом, различающееся вызывает `SubmissionConflict`. `validate_report` проверяет id сдачи, id/версию анализатора, допустимый источник evidence, диапазоны строк и точность excerpt для одной строки. Аннотации типов не валидируют произвольные данные во время исполнения, поэтому границы дополнительно проверяются явно.

`JsonlSubmissionSource` и `InMemorySubmissionSource` используются через `with`. Файловый адаптер открывает ресурс в `__enter__` и закрывает в `__exit__`, в том числе если обработка выбрасывает исключение или цикл завершён досрочно. CLI импорта превращает ошибки отдельной строки в запись `errors` и продолжает обработку.

Подробности тестов, измерения и ограничения приведены в `REPORT.md`; использование помощников при разработке описано в `AI_USAGE.md`.

## Git-теги для сдачи

После фиксации промежуточного состояния этапа А пометьте именно тот коммит тегом `stage-a`. После фиксации этой версии этапа Б поставьте итоговый тег, например:

```bash
git add .
git commit -m "Complete Backend stage B"
git tag lab-1
git tag --list
```

Если в вашем курсе для лабораторной указан другой номер, используйте `lab-N` с этим номером. Не ставьте `stage-a` на итоговый коммит этапа Б: он должен указывать на коммит этапа А.
