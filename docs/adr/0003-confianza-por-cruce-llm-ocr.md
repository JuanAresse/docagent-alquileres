# 0003 — Confianza derivada del Cruce OCR y de Evidencia verificable

La **Confianza** de un **Campo extraído** (alta, media o baja) no usa la
autoconfianza que declara el modelo: se deriva con reglas determinísticas
implementadas en `docagent.extraccion.cruce` —acuerdo entre la Extracción del
**Proveedor** y el **Cruce OCR**, y presencia de la **Evidencia** en el texto
de la página citada—. Una discrepancia entre fuentes o una evidencia no
encontrada producen confianza baja y una **Excepción**; un campo requerido
ausente queda sin Confianza (`valor=None`, causa `campo_ausente`) y también
abre una **Excepción**.

## Considered Options

- Umbral sobre la confianza autodeclarada del LLM: los modelos suelen estar
  sobreconfiados y esa confianza no está calibrada.
- Extraer solo con OCR y reglas: robusto en documentos limpios, frágil ante
  layouts variados, que es justo lo que el modelo multimodal resuelve mejor.
- Aceptar el valor del **Proveedor** cuando el OCR discrepa: esconde el error en
  vez de mostrarlo al **Operador** con ambos candidatos.

## Consequences

- Reglas de confianza (implementadas en `docagent.extraccion.cruce`):
  - **alta**: Proveedor y OCR coinciden (valores normalizados) y la Evidencia
    del Proveedor se encuentra en la página citada.
  - **media**: solo una de las dos fuentes produjo el campo, con Evidencia
    verificada en la página (por ejemplo, el OCR no está disponible).
  - **baja**: las fuentes discrepan (`discrepancia_fuentes`), o la Evidencia no
    se encuentra en la página o el bbox cae fuera de ella o no hay dimensiones
    para verificarlo (`evidencia_no_verificable`).
  - **ausente**: ninguna fuente produjo un valor normalizable; el campo queda
    sin Confianza (`valor=None`, `confianza=None`, causa `campo_ausente`) y
    `R11_campo_requerido_faltante` / `R10_confianza_minima` abren la Excepción.
- La normalización de valores (fechas, montos, nombres, CUIL) es parte del
  contrato de datos y se testea sin red.
- Toda regla de confianza es testeable con `ProveedorFalso` y `OcrFalso`.
