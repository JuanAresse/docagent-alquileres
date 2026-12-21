# 0003 — Confianza derivada del Cruce OCR y de Evidencia verificable

La **Confianza** de un **Campo extraído** (alta, media o baja) no usa la
autoconfianza que declara el modelo: se deriva con reglas determinísticas —
acuerdo entre la Extracción del **Proveedor** y el **Cruce OCR**, y presencia de
la **Evidencia** en el texto de la página citada. Una discrepancia entre
fuentes, una evidencia no encontrada o un campo requerido ausente producen
confianza baja y una **Excepción**.

## Considered Options

- Umbral sobre la confianza autodeclarada del LLM: los modelos suelen estar
  sobreconfiados y esa confianza no está calibrada.
- Extraer solo con OCR y reglas: robusto en documentos limpios, frágil ante
  layouts variados, que es justo lo que el modelo multimodal resuelve mejor.
- Aceptar el valor del **Proveedor** cuando el OCR discrepa: esconde el error en
  vez de mostrarlo al **Operador** con ambos candidatos.

## Consequences

- Reglas de confianza (para implementar en el código):
  - **alta**: Proveedor y OCR coinciden (valores normalizados) y la Evidencia
    se encuentra en la página.
  - **media**: solo una de las dos fuentes produjo el campo, con Evidencia
    verificada en la página (por ejemplo, el OCR no está disponible).
  - **baja**: las fuentes discrepan, o la Evidencia no se encuentra en la
    página, o el bbox cae fuera de la página, o ninguna fuente produjo un campo
    requerido.
- La normalización de valores (fechas, montos, nombres, CUIL) es parte del
  contrato de datos y se testea sin red.
- Toda regla de confianza es testeable con `ProveedorFalso` y `OcrFalso`.
