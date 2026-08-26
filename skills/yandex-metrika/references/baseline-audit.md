# Baseline-аудит

Сначала определить профиль и счетчик, затем получить settings, goals и завершенный период traffic. Проверить сигнал установки счетчика в выбранном проекте либо returned HTML публичного HTTPS-сайта.

Context input формирует агент:

```json
{"businessModel":"lead-generation","outcomes":["qualified lead"],"website":"https://example.com","timezone":"Europe/Moscow","currency":"RUB","confirmedByUser":true}
```

Допустимые модели: `lead-generation`, `ecommerce`, `content`, `saas`, `custom`.

Сигнал кода не доказывает, что production events реально поступают. Данные API не доказывают корректность consent, CRM или бизнес-ценность цели. Сохранять эти ограничения в результате.

После baseline использовать `actionGuidance` по правилам [outcome-guided workflow](v2-outcome-guidance.md). Значения настроек не превращать в советы автоматически: рекомендация требует mismatch, measurement blocker или подтверждённую связь с бизнес-задачей.
