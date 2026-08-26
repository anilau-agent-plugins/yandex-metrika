# Changelog

## Unreleased — подготовка 2.0.0

- New project-profile, baseline, report and journal artifacts keep only portable project/file names; baseline-to-context binding now uses the immutable context SHA instead of an absolute local path.
- Capability status now reports live compatibility per operation: only `goal.update.action` is live-verified; the three contract-tested paths remain explicitly unverified by live smoke.
- Local site evidence distinguishes literal browser `reachGoal` calls from configured server-side Metrica targets, so recommendations ask for outbox/upload proof instead of falsely claiming the primary event is absent.
- Baseline и business report теперь сериализуют CLI `Path`-аргументы в JSON-строки; добавлены регрессионные тесты WindowsPath для обоих артефактов.
- Этап 8 подтверждён live: один точно подтверждённый PUT сделал цель `is_favorite`, а независимый GET-readback совпал с ожидаемым SHA; автоматических повторов не было.
- Live provider rejection `invalid_json` for `goal.is_favorite` confirmed that this endpoint requires documented `0|1`; plans now keep strict local booleans but display and send the exact integer wire format, with a pre-network preview equality check.
- Новый update-plan сохраняет live `status: Active` в snapshot, целевом состоянии и точном request preview; status нельзя менять через spec, а другие значения блокируются fail-closed.
- Отклонённые mutation-ответы сохраняют только ограниченные структурированные код и сообщение Яндекса, без raw body, заголовков и credentials.
- Mutation readback нормализует provider-формат `is_favorite: 0|1`, поэтому failed-safe квитанция содержит SHA независимо прочитанного состояния.
- Первый live read-only preflight этапа 8 выявил и исправил Windows encoding failure: PowerShell launcher теперь принудительно включает UTF-8 для русских данных API.
- Live goal preflight нормализует документированный provider-формат `is_favorite: 0|1` в строгий boolean typed plan; произвольные значения остаются заблокированы.
- Изменение только display metadata основной цели больше не получает ложное предупреждение о разрыве сопоставимости определения и истории.
- Выполнен этап 7: версия повышена до `2.0.0-rc.1`; добавлен release-candidate gate для Python 3.10–3.13 на Windows, macOS и Linux, проверка обоих launcher и package-hygiene тест без credentials/runtime data.
- Выполнен этап 1: зафиксированы четыре будущие операции для целей `action` и `url`, разрешённые поля и условия, официальные источники и явные запреты.
- Добавлена локальная fail-closed проверка корректных и некорректных кандидатов без CLI-команд записи и без сетевых mutation-запросов.
- Выполнен этап 2: добавлены immutable live snapshot и mutation plan, 30-минутный TTL, точное полное SHA-подтверждение, identity/counter/source bindings и локальная блокировка конкурирующих операций.
- Добавлены secret-free mutation history и локальные команды просмотра плана/истории; команды применения и mutation transport отсутствуют.
- Выполнен этап 3: добавлены typed builders локальных планов создания JavaScript- и URL-целей из бизнес-контекста.
- Перед планом выполняются только GET-проверки прав и существующих целей; точные семантические дубликаты блокируются, похожие цели и требования к сайту сохраняются в плане как проверяемые предупреждения.
- Выполнен этап 4: добавлен typed builder локального плана изменения одной существующей JavaScript- или URL-цели с обязательным live GET и точным `before → after` diff.
- Скрытая смена типа, no-op, семантические дубликаты и автоматически управляемые цели блокируются. Изменение live-состояния или SHA подтверждённого бизнес-контекста аннулирует план; основная цель получает отдельное предупреждение, а `goalMap` не изменяется.
- Выполнен этап 5: добавлен закрытый typed transport для четырёх goal-операций, точная фраза `Применить <полный SHA-256>`, повторный preflight и атомарный single-use marker.
- POST/PUT отправляется ровно один раз без retry, после любой возможной доставки выполняется независимый GET-readback. Immutable receipt различает `VERIFIED`, `FAILED_SAFE` и `UNRESOLVED`; неизвестная доставка допускает только read-only reconciliation.
- Выполнен этап 6: baseline проверяет подтверждённую основную цель, дубликаты, широкие URL-условия, literal `reachGoal`, сайт, часовой пояс, robot filtering и автоцели; корректная конфигурация не получает косметических рекомендаций.
- Карточки получили бизнес-задачу, affected resource/fields, measurement benefit, risk/effort, capability status, требуемое решение владельца, technical readback и проверку завершённого периода. Квитанция `VERIFIED` сохраняет следующий measurement follow-up, но не объявляет бизнес-эффект доказанным.

## 1.0.0 — 2026-08-16

- Рекламные ссылки на приватные плагины переведены с GitHub на соответствующие русские и английские продуктовые страницы Anilau.
- Проект переведён в бесплатный open-source формат по лицензии MIT; добавлены релевантные мягкие рекомендации отдельного Yandex Direct Advisor.
- Каждый итог теперь завершается 2–4 контекстными готовыми запросами; наиболее полезный вариант помечается как рекомендуемый.
- Добавлен скрытый `auth setup --interactive`: агент обязан сам запустить setup в пользовательской консоли и автоматически продолжить после ввода token.
- Assisted OAuth onboarding теперь предлагается до ручных инструкций; добавлено обнаружение совместимых metadata Yandex Direct и правило переиспользования существующего customer-owned приложения.
- Усилен рекомендательный слой без изменения продуктовой версии: добавлены подтверждаемая карта целей, нормализованные evidence-панели и политика `conservative-v1`.
- Добавлены модельные панели и детерминированные top-3 рекомендации для лидов, ecommerce, контента и SaaS, а также observations и data gaps.
- Добавлена необязательная SHA-привязка отчета к baseline; старые context без goalMap работают в диагностическом режиме.
- Добавлены customer-owned OAuth onboarding, системное хранение токенов и несколько профилей.
- Добавлены GET-only Management/Reporting API, счетчики, цели и настройки.
- Добавлены локальная/публичная проверка сайта, baseline-аудит и адаптивные отчеты.
- Добавлены immutable snapshots, сравнение периодов, история и secret-free журнал.
- Любой не-GET запрос блокируется до сети кодом `MUTATION_NOT_AVAILABLE_IN_V1`.
