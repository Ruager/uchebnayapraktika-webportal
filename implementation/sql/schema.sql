-- Учебная схема хранения публикаций, решений модерации, апелляций и аудита.
-- Текст публикации хранится только в content_items и не включается в аудит.

CREATE TABLE content_items (
    content_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    author_ref  VARCHAR(64) NOT NULL,
    title       VARCHAR(200) NOT NULL,
    body        TEXT NOT NULL,
    status      VARCHAR(16) NOT NULL CHECK (status IN ('pending','approved','rejected','needs_review','published')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE moderation_reasons (
    reason_code  VARCHAR(32) PRIMARY KEY,
    public_label VARCHAR(120) NOT NULL,
    is_active    BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO moderation_reasons (reason_code, public_label) VALUES
    ('spam', 'Спам или массовая реклама'),
    ('prohibited_content', 'Материал нарушает опубликованные правила'),
    ('personal_data', 'В материале обнаружены персональные данные'),
    ('copyright', 'Есть вопрос по правам на материал'),
    ('other', 'Иная причина, указанная модератором')
ON CONFLICT (reason_code) DO NOTHING;

CREATE TABLE moderation_decisions (
    decision_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_id    BIGINT NOT NULL REFERENCES content_items(content_id),
    moderator_ref VARCHAR(64) NOT NULL,
    decision      VARCHAR(20) NOT NULL CHECK (decision IN ('allowed','prohibited','detailed_review')),
    reason_code   VARCHAR(32) REFERENCES moderation_reasons(reason_code),
    public_note   VARCHAR(500),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE content_appeals (
    appeal_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_id BIGINT NOT NULL REFERENCES content_items(content_id),
    author_ref VARCHAR(64) NOT NULL,
    status     VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open','upheld','overturned')),
    opened_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at  TIMESTAMPTZ,
    resolved_by VARCHAR(64)
);

CREATE UNIQUE INDEX idx_one_open_appeal_per_content ON content_appeals(content_id) WHERE status='open';

CREATE TABLE audit_events (
    event_id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_id           BIGINT REFERENCES content_items(content_id),
    external_content_ref VARCHAR(64),
    event_type           VARCHAR(40) NOT NULL,
    actor_role           VARCHAR(16) NOT NULL CHECK (actor_role IN ('author','moderator','system')),
    actor_ref            VARCHAR(64) NOT NULL,
    request_id           VARCHAR(64) NOT NULL,
    reason_code          VARCHAR(32) REFERENCES moderation_reasons(reason_code),
    occurred_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((content_id IS NOT NULL AND external_content_ref IS NULL) OR
           (content_id IS NULL AND external_content_ref IS NOT NULL))
);

CREATE INDEX idx_content_status_created ON content_items(status, created_at);
CREATE INDEX idx_decisions_content_time ON moderation_decisions(content_id, created_at DESC);
CREATE INDEX idx_appeals_status_opened ON content_appeals(status, opened_at);
CREATE INDEX idx_audit_content_time ON audit_events(content_id, occurred_at DESC);
CREATE INDEX idx_audit_external_time ON audit_events(external_content_ref, occurred_at DESC);
