-- 0017_p6_otel_span_id.sql — Span OTel real del intento durable (ticket 20).
-- Append-only: no edita 0011-0016 (0015/0016 pertenecen al ticket 19). Agrega
-- `span_id` (16 hex) a los intentos para auditoría y para construir links al
-- intento anterior en reintentos/reclamos. `trace_id` sigue siendo el
-- `trace_id` real del span del intento (32 hex).

ALTER TABLE intentos_tarea
    ADD COLUMN span_id TEXT CHECK (
        span_id IS NULL
        OR (length(span_id) = 16 AND span_id ~ '^[0-9a-f]{16}$')
    );
