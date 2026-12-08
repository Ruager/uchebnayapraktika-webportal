-- Очередь контента, ожидающего модерации.
SELECT content_id, title, created_at
FROM content_items
WHERE status = 'pending'
ORDER BY created_at;

-- Число публикаций и решений модерации по дням.
SELECT date_trunc('day', occurred_at) AS event_day, event_type, count(*) AS event_count
FROM audit_events
WHERE occurred_at >= now() - interval '7 days'
GROUP BY date_trunc('day', occurred_at), event_type
ORDER BY event_day, event_type;

-- Последнее решение и причина, доступные для прозрачного объяснения автору.
SELECT d.content_id, d.decision, r.public_label, d.public_note, d.created_at
FROM moderation_decisions AS d
LEFT JOIN moderation_reasons AS r USING (reason_code)
WHERE d.content_id = $1
ORDER BY d.created_at DESC
LIMIT 1;
