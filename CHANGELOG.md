# Changelog

## 1.0.0 — 2026-08-16

- Добавлены customer-owned OAuth onboarding, системное хранение токенов и несколько профилей.
- Добавлены GET-only Management/Reporting API, счетчики, цели и настройки.
- Добавлены локальная/публичная проверка сайта, baseline-аудит и адаптивные отчеты.
- Добавлены immutable snapshots, сравнение периодов, история и secret-free журнал.
- Любой не-GET запрос блокируется до сети кодом `MUTATION_NOT_AVAILABLE_IN_V1`.
