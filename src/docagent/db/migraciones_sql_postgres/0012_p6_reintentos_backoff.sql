-- 0012_p6_reintentos_backoff.sql — Reintentos con backoff y resultado por intento.
-- Append-only: no edita 0011. Agrega estado terminal presupuesto_agotado para
-- tareas, causa de tarea, resultado/paso/disponible_en/codigo_error en intentos.

ALTER TABLE tareas_durables
    DROP CONSTRAINT IF EXISTS tareas_durables_estado_check;

ALTER TABLE tareas_durables
    ADD CONSTRAINT tareas_durables_estado_check
    CHECK (estado IN (
        'en_cola',
        'ejecutando',
        'completada',
        'fallida',
        'presupuesto_agotado'
    ));

ALTER TABLE tareas_durables ADD COLUMN causa TEXT;

ALTER TABLE intentos_tarea
    ADD COLUMN resultado TEXT CHECK (
        resultado IS NULL OR resultado IN (
            'completado',
            'abandonado',
            'error_transitorio',
            'error_permanente',
            'intentos_agotados',
            'presupuesto_agotado'
        )
    ),
    ADD COLUMN paso TEXT CHECK (
        paso IS NULL OR paso IN (
            'recepcion',
            'clasificacion',
            'extraccion',
            'verificacion',
            'generacion'
        )
    ),
    ADD COLUMN disponible_en TIMESTAMPTZ,
    ADD COLUMN codigo_error TEXT;
