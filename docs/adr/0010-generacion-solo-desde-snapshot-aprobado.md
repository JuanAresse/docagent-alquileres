# 0010 — El contrato se genera solo desde el Snapshot aprobado, con plantilla versionada

La **Generación** de DOCX y PDF solo es posible en estado `aprobado` y toma
todos sus datos del **Snapshot aprobado**; nunca de campos sin aprobar ni de
valores recalculados. La plantilla está versionada (`contrato_locacion@1`) y
cada **Contrato generado** registra versión, hash del snapshot, versión de
plantilla, hashes de DOCX y PDF, **Operador** y fecha. La generación es
idempotente para el mismo snapshot y plantilla.

## Considered Options

- Generar desde los campos "actuales" del legajo: un cambio posterior a la
  aprobación contaminaría el contrato sin dejar rastro.
- Editar el DOCX a mano fuera del sistema: rompe la trazabilidad y la
  reproducibilidad.

## Consequences

- Un test dorado compara el texto normalizado de DOCX y PDF contra un golden
  fijo; las fechas variables se congelan en el test.
- Un campo faltante en el render falla ruidosamente con
  `dato_requerido_faltante`; dos documentos del mismo tipo con valores
  distintos fallan con `valor_en_conflicto`; no se generan contratos con
  marcadores vacíos.
- La conversión DOCX→PDF usa LibreOffice headless dentro de la imagen Docker
  (`ConvertidorPdfFalso` con reportlab en los tests deterministas).
- La Generación registra el Paso `generacion` completado, el `Contrato generado`
  y el evento `contrato_generado` en una misma transacción, después de escribir
  los archivos con temporales y `os.replace` (con compensación si falla la
  transacción). `snapshots_aprobados` y `contratos_generados` tienen triggers
  SQLite que rechazan `UPDATE` y `DELETE`; en `contrato_generado` una nueva
  llamada devuelve el contrato existente sin regenerar archivos (idempotencia).
- El contrato de demostración está marcado como documento sintético sin validez
  legal.
