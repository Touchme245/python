# Online School Submissions — лабораторные 1–2, Backend

Реализация этапов А и Б на Python: приём и валидация сдач, заменяемые источники данных, синхронные анализаторы, анализ сходства и воспроизводимая оценка качества. Проект не запускает код студентов и не использует модели ИИ.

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

## Лабораторная 2 — анализ сходства, Backend

Лабораторная 2 расширяет проект ЛР 1 и сохраняет модули приёма, валидации и анализаторов. Сервис сравнения вынесен в `src/online_school/similarity` и не зависит от хранения или HTTP API.

### Структура

- `data/lab2/submissions.jsonl` — 30 синтетических сдач с `student_id`, `assignment_id`, `family_id`, версией и разрешёнными шаблонами.
- `data/lab2/pair_labels.jsonl` — 40 размеченных пар с `derivation_relation`, `template_only` и `split`.
- `src/online_school/similarity/stream.py` — ленивое чтение JSONL и проверка записей.
- `features.py` — токенизация, исключение комментариев и служебных токенов, токеновые 3-граммы и AST-нормализация.
- `service.py` — сравнение, фильтрация по `assignment_id`, top-k, evidence, кэш и версионируемый индекс.
- `experiment.py` — подбор порога, метрики, candidate recall и измерения времени и памяти.
- `scripts/run_lab2.py` — воспроизводимый запуск, результат записывается в `reports/lab2_experiment.json`.
- `tests/test_similarity.py` — контрактные проверки лабораторной 2.

### Установка и проверки

```bash
python -m pip install -e ".[dev]"
python -m pytest -v
python scripts/run_lab2.py
submission-similarity data/lab2/submissions.jsonl fam-a-s1 --method token --top-k 5
submission-similarity data/lab2/submissions.jsonl fam-a-s1 --method ast --top-k 5 --full-scan
```

`review_required` означает только необходимость ручного разбора, а не вердикт о нарушении. Для Windows вместо `python` можно использовать `py`.

### Методы

Token baseline разбирает исходник через `tokenize`, исключает комментарии и форматные токены, нормализует идентификаторы и литералы и сравнивает множества токеновых 3-грамм через Jaccard. Если объединение пусто, возвращается `score=null` и `insufficient_data`.

AST-метод строит синтаксическое дерево и последовательно нормализует имена по первому появлению. При `SyntaxError` AST-оценка недоступна, а token baseline может использовать частично извлечённые токены с явной ошибкой разбора.

Evidence содержит диапазоны существующих строк обоих исходников. Совпадения с разрешённым шаблоном учитываются отдельно и не должны автоматически превращаться в обвинение. Self-match и версии того же студента исключаются из межстуденческих кандидатов.

### Корпус и эксперимент

Семейства `fam-a`–`fam-c` используются для настройки порога, `fam-d`–`fam-f` — для оценки. Производные одного семейства не пересекают границу разбиения. В отчёте фиксируются seed `20261025`, окружение, параметры, выбранные пороги, матрица ошибок, precision, recall, F1, доля неопределённых результатов, candidate recall и медианы wall time и peak memory для 100, 1000 и 5000 записей. Нагрузочные записи синтетические и не используются для оценки качества.

### Ограничения

Корпус синтетический и мал, поэтому метрики не характеризуют реальных студентов. Нормализация имён и литералов может сближать независимые решения, а общие разрешённые шаблоны могут повышать сходство. Индекс по 3-граммам может пропускать кандидатов без общих признаков; на текущем корпусе он не даёт ускорения, так как общие n-граммы оставляют почти всех кандидатов. Ни score, ни evidence сами по себе не доказывают заимствование.

Подробные измерения и разбор ошибок приведены в `REPORT_LAB2.md`.

## Лабораторная 3 — конкурентная обработка и состояние, Backend

Лабораторная 3 добавляет управляемый исполнитель заданий, постоянное хранение и HTTP API. Выбран основной уровень Backend: FastAPI, PostgreSQL, SQLAlchemy, Alembic, тестовый auth-адаптер с непрозрачными токенами. Для локальных тестов используется SQLite; Compose поднимает PostgreSQL.

### Компоненты

- `src/online_school/jobs/executor.py` — asyncio-очередь, `ThreadPoolExecutor`, лимиты `concurrency_limit` и `queue_limit`, тайм-аут, отмена, восстановление и повторы временных ошибок.
- `src/online_school/jobs/errors.py` — классификация ошибок: `AnalyzerTransientError`, `AnalyzerPermanentError`, `QueueFullError`, `JobConflictError`.
- `src/online_school/api/` — FastAPI-приложение, SQLAlchemy-модели, репозиторий сдач, хранилище заданий, сериализаторы и проверка доступа.
- `migrations/` — Alembic-миграции схемы `assignments`, `submissions`, `analysis_jobs`, `analysis_reports`.
- `docker-compose.yml`, `Dockerfile`, `.env.example` — запуск API и PostgreSQL.

### Запуск и проверки

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python scripts/run_lab3.py
alembic upgrade head
```

Локальный API без Docker:

```bash
set DATABASE_URL=sqlite:///./online_school.db
set CREATE_SCHEMA=true
set PYTHONPATH=src
uvicorn online_school.api.app:create_app --factory --reload
```

Docker Compose:

```bash
copy .env.example .env
# заменить POSTGRES_PASSWORD и AUTH_TOKENS_JSON в .env
docker compose up --build
```

Секреты и токены задаются только через окружение; `.env` не коммитится. В `AUTH_TOKENS_JSON` перечислены фиксированные непрозрачные токены учебного auth-адаптера.

### HTTP API

| Метод | Маршрут | Назначение |
| --- | --- | --- |
| `POST` | `/submissions` | приём сдачи; `201` для новой, `200` для дубликата, `409` для конфликта |
| `GET` | `/submissions/{id}` | чтение своей сдачи студентом или сдачи своего задания преподавателем |
| `POST` | `/submissions/{id}/analysis` | постановка задания, требуется `Idempotency-Key`; успех — `202`, конфликт — `409` |
| `GET` | `/jobs/{id}` | статус задания с доступом только к своей сдаче или своему заданию |
| `GET` | `/submissions/{id}/reports` | канонические отчёты по сдаче |
| `POST` | `/jobs/{id}/cancel` | отмена до старта или во время выполнения |
| `GET` | `/health/live` | liveness-проверка процесса |
| `GET` | `/health/ready` | readiness-проверка исполнителя и БД |
| `GET` | `/diagnostics/summary` | сводка по статусам, длительности и повторам для преподавателя |

Студент видит только собственные сдачи, преподаватель — только сдачи заданий со своим `teacher_id`. Произвольный `student_id` в запросе не даёт доступа. Недоступный объект возвращает `404`, чтобы не раскрывать его существование.

### Модель выполнения и состояния

`queued -> running -> succeeded | failed | timed_out | cancelled`; временная ошибка переводит задание в `retrying`, после чего оно снова становится `running`. При остановке процесса выполнение переводится в `interrupted`, а при старте `recover_incomplete` возвращает незавершённые задания в `queued`. Готовый отчёт и статус `succeeded` записываются в одной транзакции; уникальный индекс допускает не более одного канонического отчёта на задание. Повторная запись после тайм-аута идемпотентна.

Очередь ограничена, при переполнении API возвращает `429 QUEUE_FULL` и сохраняет исходную сдачу. Исполнитель не проглатывает `CancelledError`; после `stop()` пул потоков закрывается с ожиданием. Один экземпляр сервиса использует один worker-процесс с пулом потоков; отдельная durable-очередь не реализована.

### Измерения

`python scripts/run_lab3.py` записывает `reports/lab3_experiment.json`. На локальном окружении (Python 3.11, Windows, 12 CPU) 20 заданий с задержкой 20 мс дали 0.452 с при `concurrency=1` и 0.171 с при `concurrency=3` (ускорение 2.65, ошибок 0). Потоки для задержанного источника дали ускорение 3.91; процессы для небольшого CPU-анализа на Windows дали 0.41 из-за накладных расходов на запуск процессов. Поэтому по умолчанию используется пул потоков: он снимает ожидание с event loop, а для коротких CPU-задач процессы не окупаются. Подробности и ограничения — в `REPORT_LAB3.md`.
