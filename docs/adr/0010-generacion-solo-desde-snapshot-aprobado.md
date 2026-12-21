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
- Un campo faltante en el render falla ruidosamente; no se generan contratos
  con marcadores vacíos.
- La conversión DOCX→PDF usa LibreOffice headless dentro de la imagen Docker.
- El contrato de demostración está marcado como documento sintético sin validez
  legal.
