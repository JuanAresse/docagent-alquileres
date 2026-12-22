"""Procesador de Legajos: runner idempotente y reanudable de Pasos (ADR 0006).

Interfaz pública:
- ``procesar(legajo_id) -> EstadoLegajo``: valida el estado del Legajo
  (``ingresado``, ``en_procesamiento`` o ``error_procesamiento``; 409
  ``transicion_invalida`` en cualquier otro sin modificar nada), registra los
  Pasos pendientes y ejecuta en orden los Pasos implementados que no estén
  ``completado`` con la misma clave de idempotencia.
- ``pasos(legajo_id) -> list[Paso]``.

Los Pasos implementados son **Clasificación** y **Extracción**; Verificación
queda ``pendiente`` (ticket 05), por lo que el Legajo termina en
``en_procesamiento`` si no hubo fallos.

- Clasificación confirma en una sola transacción su estado, las clasificaciones,
  el uso del Proveedor y sus eventos de Auditoría; un fallo deja el Paso
  ``fallido`` y el Legajo en ``error_procesamiento`` sin resultados parciales.
- Extracción persiste por Documento la caché de la propuesta del Proveedor (con
  su uso) y la del texto OCR antes de continuar con el siguiente Documento, de
  modo que un fallo no pierde lo ya pagado; al completar todos los Documentos
  guarda los Campos extraídos (UPSERT), completa el Paso, registra Auditoría y
  actualiza el Legajo en una sola transacción.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from docagent.almacen import AlmacenContenido
from docagent.auditoria import Auditoria
from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.dominio import (
    ErrorConflicto,
    ErrorDominio,
    ErrorNoEncontrado,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
    TipoDocumento,
)
from docagent.extraccion.campos import campos_de_tipo
from docagent.extraccion.cruce import evaluar_campo
from docagent.extraccion.modelos import ResultadoCruce
from docagent.extraccion.parsers_ocr import parsear_ocr
from docagent.extraccion.repositorio import (
    guardar_cache_extraccion,
    guardar_cache_ocr,
    guardar_campos_documento,
    leer_cache_extraccion,
    leer_cache_ocr,
)
from docagent.ingreso import (
    Documento,
    documentos_de_legajo,
    obtener_legajo,
)
from docagent.ocr import ErrorOcr, MotorOcr, TextoPorPagina
from docagent.pipeline.entradas import (
    VERSION_CLASIFICACION,
    VERSION_EXTRACCION,
    VERSION_RECEPCION,
    VERSION_VERIFICACION,
    hash_entradas_clasificacion,
    hash_entradas_extraccion,
    hash_entradas_recepcion,
    hash_entradas_verificacion,
)
from docagent.pipeline.modelos import ClasificacionDocumento, ErrorPaso, Paso
from docagent.pipeline.repositorio import (
    obtener_clasificaciones,
    obtener_pasos,
)
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorPresupuestoExcedido,
    ErrorProveedor,
    PropuestaClasificacion,
    Proveedor,
    Resultado,
    UsoProveedor,
)
from docagent.reloj import Reloj, asegurar_utc, formatear_utc

logger = logging.getLogger("docagent.pipeline")

ACTOR_SISTEMA = "sistema"
CODIGO_TRANSICION_INVALIDA = "transicion_invalida"

ESTADOS_PROCESABLES: frozenset[EstadoLegajo] = frozenset(
    {
        EstadoLegajo.INGRESADO,
        EstadoLegajo.EN_PROCESAMIENTO,
        EstadoLegajo.ERROR_PROCESAMIENTO,
    }
)

_VERSIONES_PASO: dict[NombrePaso, str] = {
    NombrePaso.RECEPCION: VERSION_RECEPCION,
    NombrePaso.CLASIFICACION: VERSION_CLASIFICACION,
    NombrePaso.EXTRACCION: VERSION_EXTRACCION,
    NombrePaso.VERIFICACION: VERSION_VERIFICACION,
}


@dataclass(frozen=True)
class _ResultadoClasificacion:
    documento: Documento
    resultado: Resultado[PropuestaClasificacion]


@dataclass(frozen=True)
class _DocumentoExtraido:
    documento: Documento
    tipo: TipoDocumento
    campos: list[ResultadoCruce]
    llamada_proveedor: bool
    cache_extraccion: bool
    llamada_ocr: bool
    cache_ocr: bool
    campos_ignorados: int
    motivos: list[dict[str, Any]]


class Procesador:
    """Ejecuta o reanuda el pipeline de un Legajo usando el registro de Pasos."""

    def __init__(
        self,
        *,
        db: BaseDatos,
        auditoria: Auditoria,
        proveedor: Proveedor,
        reloj: Reloj,
        data_dir: Path,
        operador: str,
        ocr: MotorOcr | None = None,
        presupuesto_usd_legajo: Decimal = Decimal("0.25"),
    ) -> None:
        presupuesto = Decimal(presupuesto_usd_legajo)
        if not presupuesto.is_finite() or presupuesto <= 0:
            raise ValueError("El presupuesto por legajo debe ser un monto decimal mayor que cero.")
        self._db = db
        self._auditoria = auditoria
        self._proveedor = proveedor
        self._reloj = reloj
        self._almacen = AlmacenContenido(data_dir)
        self._operador = operador
        self._ocr = ocr
        self._presupuesto_legajo = presupuesto

    # ------------------------------------------------------------------ API

    def procesar(self, legajo_id: str) -> EstadoLegajo:
        """Ejecuta o reanuda el pipeline y devuelve el Estado del legajo resultante."""
        legajo = obtener_legajo(self._db, legajo_id)
        self._validar_estado(legajo.estado)
        self._preparar(legajo_id)
        self._ejecutar_pasos(legajo_id)
        return obtener_legajo(self._db, legajo_id).estado

    def pasos(self, legajo_id: str) -> list[Paso]:
        """Pasos persistidos del Legajo en orden del pipeline."""
        obtener_legajo(self._db, legajo_id)
        return obtener_pasos(self._db, legajo_id)

    # ------------------------------------------------------------- internos

    def _validar_estado(self, estado: EstadoLegajo) -> None:
        if estado not in ESTADOS_PROCESABLES:
            raise ErrorConflicto(
                f"El legajo no se puede procesar en estado '{estado.value}'.",
                codigo=CODIGO_TRANSICION_INVALIDA,
            )

    def _pasos_implementados(self) -> tuple[NombrePaso, ...]:
        # El ticket 05 suma VERIFICACION.
        return (NombrePaso.CLASIFICACION, NombrePaso.EXTRACCION)

    def _claves_de_entrada(
        self,
        legajo_id: str,
        documentos: list[Documento],
        clasificaciones: dict[int, ClasificacionDocumento],
    ) -> dict[NombrePaso, tuple[str, str]]:
        legajo = obtener_legajo(self._db, legajo_id)
        return {
            NombrePaso.RECEPCION: (
                VERSION_RECEPCION,
                hash_entradas_recepcion(documentos, legajo.fecha_referencia),
            ),
            NombrePaso.CLASIFICACION: (
                VERSION_CLASIFICACION,
                hash_entradas_clasificacion(documentos, self._proveedor),
            ),
            NombrePaso.EXTRACCION: (
                VERSION_EXTRACCION,
                hash_entradas_extraccion(
                    documentos, clasificaciones, self._proveedor, self._ocr
                ),
            ),
            NombrePaso.VERIFICACION: (
                VERSION_VERIFICACION,
                hash_entradas_verificacion(documentos, legajo.fecha_referencia),
            ),
        }

    def _preparar(self, legajo_id: str) -> None:
        """Pasa el Legajo a ``en_procesamiento`` y registra los Pasos faltantes."""
        legajo = obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        pasos_actuales = {paso.paso: paso for paso in obtener_pasos(self._db, legajo_id)}
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)

        with self._db.transaccion() as con:
            fila = con.execute(
                "SELECT estado FROM legajos WHERE id = ?", (legajo_id,)
            ).fetchone()
            if fila is None:
                raise ErrorNoEncontrado(
                    "El legajo no existe.", codigo="legajo_no_encontrado"
                )
            estado_actual = EstadoLegajo(str(fila["estado"]))
            self._validar_estado(estado_actual)
            momento_txt = formatear_utc(asegurar_utc(self._reloj()))

            if estado_actual is not EstadoLegajo.EN_PROCESAMIENTO:
                con.execute(
                    "UPDATE legajos SET estado = ?, actualizado_en = ? WHERE id = ?",
                    (EstadoLegajo.EN_PROCESAMIENTO.value, momento_txt, legajo_id),
                )
                self._auditoria.registrar(
                    legajo_id,
                    "procesamiento_iniciado",
                    self._operador,
                    {
                        "estado_anterior": estado_actual.value,
                        "estado": EstadoLegajo.EN_PROCESAMIENTO.value,
                        "trace_id": None,
                    },
                )

            for paso in (
                NombrePaso.RECEPCION,
                NombrePaso.CLASIFICACION,
                NombrePaso.EXTRACCION,
                NombrePaso.VERIFICACION,
            ):
                version, hash_entradas = claves[paso]
                existente = pasos_actuales.get(paso)
                if existente is None:
                    if paso is NombrePaso.RECEPCION:
                        self._registrar_recepcion_completada(
                            con,
                            legajo_id=legajo_id,
                            documentos=documentos,
                            fecha_recepcion=legajo.fecha_recepcion,
                            fecha_referencia=legajo.fecha_referencia.isoformat(),
                            version=version,
                            hash_entradas=hash_entradas,
                            momento_txt=momento_txt,
                        )
                    else:
                        con.execute(
                            "INSERT INTO pasos (legajo_id, paso, estado, version_paso, "
                            "hash_entradas, intento, iniciado_en, terminado_en, error_json, "
                            "resultado_json, creado_en, actualizado_en) "
                            "VALUES (?, ?, ?, ?, ?, 0, NULL, NULL, NULL, NULL, ?, ?)",
                            (
                                legajo_id,
                                paso.value,
                                EstadoPaso.PENDIENTE.value,
                                version,
                                hash_entradas,
                                momento_txt,
                                momento_txt,
                            ),
                        )
                elif existente.estado is EstadoPaso.PENDIENTE and (
                    existente.version_paso != version
                    or existente.hash_entradas != hash_entradas
                ):
                    con.execute(
                        "UPDATE pasos SET version_paso = ?, hash_entradas = ?, "
                        "actualizado_en = ? WHERE legajo_id = ? AND paso = ?",
                        (version, hash_entradas, momento_txt, legajo_id, paso.value),
                    )

    def _registrar_recepcion_completada(
        self,
        con: sqlite3.Connection,
        *,
        legajo_id: str,
        documentos: list[Documento],
        fecha_recepcion: datetime,
        fecha_referencia: str,
        version: str,
        hash_entradas: str,
        momento_txt: str,
    ) -> None:
        """Registra el Paso ``recepcion`` completado a partir de lo ya persistido en la carga."""
        recepcion_txt = formatear_utc(fecha_recepcion)
        resultado: dict[str, Any] = {
            "cantidad_documentos": len(documentos),
            "fecha_referencia": fecha_referencia,
            "documentos": [
                {"documento_id": documento.id, "sha256": documento.sha256}
                for documento in documentos
            ],
        }
        con.execute(
            "INSERT INTO pasos (legajo_id, paso, estado, version_paso, hash_entradas, "
            "intento, iniciado_en, terminado_en, error_json, resultado_json, creado_en, "
            "actualizado_en) VALUES (?, ?, ?, ?, ?, 1, ?, ?, NULL, ?, ?, ?)",
            (
                legajo_id,
                NombrePaso.RECEPCION.value,
                EstadoPaso.COMPLETADO.value,
                version,
                hash_entradas,
                recepcion_txt,
                recepcion_txt,
                serializar_canonico(resultado),
                momento_txt,
                momento_txt,
            ),
        )
        self._auditoria.registrar(
            legajo_id,
            "paso_completado",
            ACTOR_SISTEMA,
            {
                "paso": NombrePaso.RECEPCION.value,
                "estado": EstadoPaso.COMPLETADO.value,
                "version_paso": version,
                "hash_entradas": hash_entradas,
                "intento": 1,
                "cantidad_documentos": len(documentos),
                "cantidad_llamadas": 0,
                "trace_id": None,
            },
        )

    def _ejecutar_pasos(self, legajo_id: str) -> None:
        for paso in self._pasos_implementados():
            obtener_legajo(self._db, legajo_id)
            documentos = documentos_de_legajo(self._db, legajo_id)
            clasificaciones = obtener_clasificaciones(self._db, legajo_id)
            claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
            version, hash_entradas = claves[paso]
            existente = next(
                (item for item in obtener_pasos(self._db, legajo_id) if item.paso is paso),
                None,
            )
            if (
                existente is not None
                and existente.estado is EstadoPaso.COMPLETADO
                and existente.version_paso == version
                and existente.hash_entradas == hash_entradas
            ):
                continue

            intento = (existente.intento if existente is not None else 0) + 1
            self._marcar_en_curso(
                legajo_id=legajo_id,
                paso=paso,
                existente=existente,
                version=version,
                hash_entradas=hash_entradas,
                intento=intento,
            )
            try:
                if paso is NombrePaso.CLASIFICACION:
                    resultados = self._clasificar(legajo_id, documentos)
                    self._completar_clasificacion(
                        legajo_id=legajo_id,
                        version=version,
                        hash_entradas=hash_entradas,
                        intento=intento,
                        resultados=resultados,
                    )
                elif paso is NombrePaso.EXTRACCION:
                    extraidos = self._extraer(legajo_id, documentos, clasificaciones)
                    self._completar_extraccion(
                        legajo_id=legajo_id,
                        version=version,
                        hash_entradas=hash_entradas,
                        intento=intento,
                        resultados=extraidos,
                    )
                else:  # pragma: no cover - solo CLASIFICACION y EXTRACCION en este ticket
                    continue
            except Exception as exc:
                self._registrar_fallo(
                    legajo_id=legajo_id,
                    paso=paso,
                    version=version,
                    hash_entradas=hash_entradas,
                    intento=intento,
                    exc=exc,
                )
                return
            self._refrescar_pendientes(legajo_id)

    def _refrescar_pendientes(self, legajo_id: str) -> None:
        """Actualiza versión y hash de entradas de los Pasos aún ``pendiente``.

        Así el detalle refleja las entradas vigentes tras completar un Paso
        anterior y una segunda llamada a ``procesar`` no cambia nada.
        """
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
        pasos = obtener_pasos(self._db, legajo_id)
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        with self._db.transaccion() as con:
            for paso in pasos:
                if paso.estado is not EstadoPaso.PENDIENTE or paso.paso not in claves:
                    continue
                version, hash_entradas = claves[paso.paso]
                if paso.version_paso == version and paso.hash_entradas == hash_entradas:
                    continue
                con.execute(
                    "UPDATE pasos SET version_paso = ?, hash_entradas = ?, actualizado_en = ? "
                    "WHERE legajo_id = ? AND paso = ?",
                    (version, hash_entradas, momento_txt, legajo_id, paso.paso.value),
                )

    def _marcar_en_curso(
        self,
        *,
        legajo_id: str,
        paso: NombrePaso,
        existente: Paso | None,
        version: str,
        hash_entradas: str,
        intento: int,
    ) -> None:
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        with self._db.transaccion() as con:
            if existente is None:
                con.execute(
                    "INSERT INTO pasos (legajo_id, paso, estado, version_paso, "
                    "hash_entradas, intento, iniciado_en, terminado_en, error_json, "
                    "resultado_json, creado_en, actualizado_en) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?)",
                    (
                        legajo_id,
                        paso.value,
                        EstadoPaso.EN_CURSO.value,
                        version,
                        hash_entradas,
                        intento,
                        momento_txt,
                        momento_txt,
                        momento_txt,
                    ),
                )
            else:
                con.execute(
                    "UPDATE pasos SET estado = ?, version_paso = ?, hash_entradas = ?, "
                    "intento = ?, iniciado_en = ?, terminado_en = NULL, error_json = NULL, "
                    "resultado_json = NULL, actualizado_en = ? "
                    "WHERE legajo_id = ? AND paso = ?",
                    (
                        EstadoPaso.EN_CURSO.value,
                        version,
                        hash_entradas,
                        intento,
                        momento_txt,
                        momento_txt,
                        legajo_id,
                        paso.value,
                    ),
                )
            self._auditoria.registrar(
                legajo_id,
                "paso_iniciado",
                ACTOR_SISTEMA,
                {
                    "paso": paso.value,
                    "version_paso": version,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "trace_id": None,
                },
            )

    def _costo_legajo_usd(self, legajo_id: str) -> Decimal:
        """Costo real acumulado del Legajo según las filas de ``uso_proveedor``."""
        with self._db.lectura() as con:
            filas = con.execute(
                "SELECT costo_estimado_usd FROM uso_proveedor WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchall()
        return sum(
            (Decimal(str(fila["costo_estimado_usd"])) for fila in filas),
            Decimal("0"),
        )

    def _verificar_presupuesto_legajo(
        self, legajo_id: str, costo_en_curso: Decimal = Decimal("0")
    ) -> None:
        """Guardia de presupuesto por Legajo antes de llamar al Proveedor.

        Suma el costo persistido en ``uso_proveedor`` del Legajo más el costo ya
        pagado en el Paso en curso (la Clasificación persiste su uso recién al
        completar el Paso). Si el acumulado ya alcanzó el tope, no se hace la
        llamada: el Paso falla con ``presupuesto_excedido``.
        """
        acumulado = self._costo_legajo_usd(legajo_id) + costo_en_curso
        if acumulado >= self._presupuesto_legajo:
            logger.warning(
                "presupuesto_legajo_excedido",
                extra={
                    "datos": {
                        "legajo_id": legajo_id,
                        "limite_usd": str(self._presupuesto_legajo),
                        "acumulado_usd": str(acumulado),
                    }
                },
            )
            raise ErrorPresupuestoExcedido(
                "Presupuesto del legajo agotado: el costo acumulado alcanzó el tope "
                "configurado; no se realizó la llamada al Proveedor."
            )

    def _clasificar(
        self, legajo_id: str, documentos: list[Documento]
    ) -> list[_ResultadoClasificacion]:
        resultados: list[_ResultadoClasificacion] = []
        costo_en_curso = Decimal("0")
        for documento in documentos:
            self._verificar_presupuesto_legajo(legajo_id, costo_en_curso)
            contenido = self._almacen.leer(documento.sha256)
            entrada = DocumentoEntrada(
                id=documento.id,
                sha256=documento.sha256,
                tipo_archivo=documento.tipo_archivo,
                paginas=documento.paginas,
                contenido=contenido,
            )
            resultado = self._proveedor.clasificar(entrada)
            costo_en_curso += resultado.uso.costo_estimado_usd
            resultados.append(_ResultadoClasificacion(documento=documento, resultado=resultado))
        return resultados

    def _completar_clasificacion(
        self,
        *,
        legajo_id: str,
        version: str,
        hash_entradas: str,
        intento: int,
        resultados: list[_ResultadoClasificacion],
    ) -> None:
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        resultado_paso: dict[str, Any] = {
            "cantidad_documentos": len(resultados),
            "cantidad_llamadas": len(resultados),
            "clasificaciones": [
                {
                    "documento_id": item.documento.id,
                    "tipo": item.resultado.propuesta.tipo.value,
                    "calidad": item.resultado.propuesta.calidad.value,
                    "confianza": item.resultado.propuesta.confianza.value,
                }
                for item in resultados
            ],
        }
        with self._db.transaccion() as con:
            for item in resultados:
                documento = item.documento
                propuesta = item.resultado.propuesta
                uso = item.resultado.uso
                con.execute(
                    "INSERT INTO clasificaciones_documento (documento_id, legajo_id, tipo, "
                    "calidad, confianza, proveedor, modelo, version_prompt, creado_en, "
                    "actualizado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (documento_id) DO UPDATE SET tipo = excluded.tipo, "
                    "calidad = excluded.calidad, confianza = excluded.confianza, "
                    "proveedor = excluded.proveedor, modelo = excluded.modelo, "
                    "version_prompt = excluded.version_prompt, "
                    "actualizado_en = excluded.actualizado_en",
                    (
                        documento.id,
                        legajo_id,
                        propuesta.tipo.value,
                        propuesta.calidad.value,
                        propuesta.confianza.value,
                        uso.proveedor,
                        uso.modelo,
                        uso.version_prompt,
                        momento_txt,
                        momento_txt,
                    ),
                )
                con.execute(
                    "INSERT INTO uso_proveedor (legajo_id, paso, documento_id, proveedor, "
                    "modelo, version_prompt, tokens_entrada, tokens_salida, "
                    "costo_estimado_usd, latencia_ms, trace_id, creado_en) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                    (
                        legajo_id,
                        NombrePaso.CLASIFICACION.value,
                        documento.id,
                        uso.proveedor,
                        uso.modelo,
                        uso.version_prompt,
                        uso.tokens_entrada,
                        uso.tokens_salida,
                        str(uso.costo_estimado_usd),
                        uso.latencia_ms,
                        momento_txt,
                    ),
                )
                self._auditoria.registrar(
                    legajo_id,
                    "documento_clasificado",
                    ACTOR_SISTEMA,
                    {
                        "paso": NombrePaso.CLASIFICACION.value,
                        "documento_id": documento.id,
                        "sha256": documento.sha256,
                        "proveedor": uso.proveedor,
                        "modelo": uso.modelo,
                        "version_prompt": uso.version_prompt,
                        "tipo": propuesta.tipo.value,
                        "calidad": propuesta.calidad.value,
                        "confianza": propuesta.confianza.value,
                        "trace_id": None,
                    },
                )
            con.execute(
                "UPDATE pasos SET estado = ?, terminado_en = ?, error_json = NULL, "
                "resultado_json = ?, actualizado_en = ? WHERE legajo_id = ? AND paso = ?",
                (
                    EstadoPaso.COMPLETADO.value,
                    momento_txt,
                    serializar_canonico(resultado_paso),
                    momento_txt,
                    legajo_id,
                    NombrePaso.CLASIFICACION.value,
                ),
            )
            self._auditoria.registrar(
                legajo_id,
                "paso_completado",
                ACTOR_SISTEMA,
                {
                    "paso": NombrePaso.CLASIFICACION.value,
                    "estado": EstadoPaso.COMPLETADO.value,
                    "version_paso": version,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "cantidad_documentos": len(resultados),
                    "cantidad_llamadas": len(resultados),
                    "trace_id": None,
                },
            )
            con.execute(
                "UPDATE legajos SET actualizado_en = ? WHERE id = ?",
                (momento_txt, legajo_id),
            )
        logger.info(
            "paso_completado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": NombrePaso.CLASIFICACION.value,
                    "intento": intento,
                    "cantidad_documentos": len(resultados),
                    "cantidad_llamadas": len(resultados),
                }
            },
        )

    def _entrada_de(self, documento: Documento) -> DocumentoEntrada:
        contenido = self._almacen.leer(documento.sha256)
        return DocumentoEntrada(
            id=documento.id,
            sha256=documento.sha256,
            tipo_archivo=documento.tipo_archivo,
            paginas=documento.paginas,
            contenido=contenido,
        )

    def _insertar_uso_extraccion(
        self,
        con: sqlite3.Connection,
        *,
        legajo_id: str,
        documento_id: int,
        uso: UsoProveedor,
        momento_txt: str,
    ) -> None:
        con.execute(
            "INSERT INTO uso_proveedor (legajo_id, paso, documento_id, proveedor, "
            "modelo, version_prompt, tokens_entrada, tokens_salida, "
            "costo_estimado_usd, latencia_ms, trace_id, creado_en) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
            (
                legajo_id,
                NombrePaso.EXTRACCION.value,
                documento_id,
                uso.proveedor,
                uso.modelo,
                uso.version_prompt,
                uso.tokens_entrada,
                uso.tokens_salida,
                str(uso.costo_estimado_usd),
                uso.latencia_ms,
                momento_txt,
            ),
        )

    def _extraer(
        self,
        legajo_id: str,
        documentos: list[Documento],
        clasificaciones: dict[int, ClasificacionDocumento],
    ) -> list[_DocumentoExtraido]:
        """Llama Proveedor y OCR por Documento con caché persistida por Documento.

        Cada llamada real se guarda en su caché junto con su ``uso_proveedor``
        en una transacción por Documento antes de continuar: un fallo posterior
        no pierde lo ya pagado y el reintento no repite llamadas.
        """
        resultados: list[_DocumentoExtraido] = []
        for documento in documentos:
            clasificacion = clasificaciones.get(documento.id)
            if clasificacion is None:
                raise ErrorDominio(
                    "El documento no tiene Clasificación persistida.",
                    codigo="documento_sin_clasificar",
                )
            tipo = clasificacion.tipo
            if tipo is TipoDocumento.OTRO:
                resultados.append(
                    _DocumentoExtraido(
                        documento=documento,
                        tipo=tipo,
                        campos=[],
                        llamada_proveedor=False,
                        cache_extraccion=False,
                        llamada_ocr=False,
                        cache_ocr=False,
                        campos_ignorados=0,
                        motivos=[],
                    )
                )
                continue

            entrada = self._entrada_de(documento)
            cache_proveedor = leer_cache_extraccion(
                self._db,
                sha256=documento.sha256,
                tipo=tipo,
                proveedor=self._proveedor.nombre,
                modelo=self._proveedor.modelo_extraccion,
                version_prompt=self._proveedor.version_prompt_extraccion,
            )
            if cache_proveedor is not None:
                resultado_proveedor = cache_proveedor
                llamada_proveedor = False
                hubo_cache_extraccion = True
            else:
                self._verificar_presupuesto_legajo(legajo_id)
                resultado_proveedor = self._proveedor.extraer(entrada, tipo)
                momento_txt = formatear_utc(asegurar_utc(self._reloj()))
                with self._db.transaccion() as con:
                    guardar_cache_extraccion(
                        con,
                        sha256=documento.sha256,
                        tipo=tipo,
                        proveedor=self._proveedor.nombre,
                        modelo=self._proveedor.modelo_extraccion,
                        version_prompt=self._proveedor.version_prompt_extraccion,
                        resultado=resultado_proveedor,
                        creado_en=momento_txt,
                    )
                    self._insertar_uso_extraccion(
                        con,
                        legajo_id=legajo_id,
                        documento_id=documento.id,
                        uso=resultado_proveedor.uso,
                        momento_txt=momento_txt,
                    )
                llamada_proveedor = True
                hubo_cache_extraccion = False

            texto_ocr = TextoPorPagina(paginas=[])
            llamada_ocr = False
            hubo_cache_ocr = False
            if self._ocr is not None:
                cache_ocr = leer_cache_ocr(
                    self._db,
                    sha256=documento.sha256,
                    motor=self._ocr.nombre,
                    version=self._ocr.version,
                )
                if cache_ocr is not None:
                    texto_ocr = cache_ocr
                    hubo_cache_ocr = True
                else:
                    texto_ocr = self._ocr.ocr(entrada)
                    momento_txt = formatear_utc(asegurar_utc(self._reloj()))
                    with self._db.transaccion() as con:
                        guardar_cache_ocr(
                            con,
                            sha256=documento.sha256,
                            motor=self._ocr.nombre,
                            version=self._ocr.version,
                            texto=texto_ocr,
                            creado_en=momento_txt,
                        )
                    llamada_ocr = True

            catalogo = campos_de_tipo(tipo)
            campos_ocr = parsear_ocr(tipo, texto_ocr)
            campos: list[ResultadoCruce] = []
            motivos: list[dict[str, Any]] = []
            for campo in catalogo:
                propuesta_campo = resultado_proveedor.propuesta.campos.get(campo)
                resultado_campo = evaluar_campo(
                    campo,
                    propuesta_campo,
                    campos_ocr.get(campo),
                    texto_ocr.paginas,
                )
                campos.append(resultado_campo)
                if resultado_campo.motivo_proveedor is not None:
                    motivos.append(
                        {
                            "documento_id": documento.id,
                            "campo": campo,
                            "fuente": "proveedor",
                            "motivo": resultado_campo.motivo_proveedor,
                        }
                    )
                if resultado_campo.motivo_ocr is not None:
                    motivos.append(
                        {
                            "documento_id": documento.id,
                            "campo": campo,
                            "fuente": "ocr",
                            "motivo": resultado_campo.motivo_ocr,
                        }
                    )
            campos_ignorados = sum(
                1 for nombre in resultado_proveedor.propuesta.campos if nombre not in catalogo
            )
            resultados.append(
                _DocumentoExtraido(
                    documento=documento,
                    tipo=tipo,
                    campos=campos,
                    llamada_proveedor=llamada_proveedor,
                    cache_extraccion=hubo_cache_extraccion,
                    llamada_ocr=llamada_ocr,
                    cache_ocr=hubo_cache_ocr,
                    campos_ignorados=campos_ignorados,
                    motivos=motivos,
                )
            )
        return resultados

    def _completar_extraccion(
        self,
        *,
        legajo_id: str,
        version: str,
        hash_entradas: str,
        intento: int,
        resultados: list[_DocumentoExtraido],
    ) -> None:
        """Persiste todos los Campos extraídos y completa el Paso en una transacción."""
        campos_todos = [campo for item in resultados for campo in item.campos]
        por_confianza: dict[str, int] = {"alta": 0, "media": 0, "baja": 0}
        por_causa: dict[str, int] = {
            "discrepancia_fuentes": 0,
            "evidencia_no_verificable": 0,
            "campo_ausente": 0,
        }
        for campo in campos_todos:
            if campo.confianza is not None:
                por_confianza[campo.confianza.value] += 1
            if campo.causa_baja is not None:
                por_causa[campo.causa_baja.value] += 1
        documentos_extraidos = [
            item for item in resultados if item.tipo is not TipoDocumento.OTRO
        ]
        llamadas_proveedor = sum(1 for item in resultados if item.llamada_proveedor)
        llamadas_ocr = sum(1 for item in resultados if item.llamada_ocr)
        cache_hits_extraccion = sum(1 for item in resultados if item.cache_extraccion)
        cache_hits_ocr = sum(1 for item in resultados if item.cache_ocr)
        resultado_paso: dict[str, Any] = {
            "cantidad_documentos": len(resultados),
            "cantidad_documentos_extraidos": len(documentos_extraidos),
            "cantidad_campos": len(campos_todos),
            "campos_ausentes": sum(1 for campo in campos_todos if campo.valor is None),
            "por_confianza": por_confianza,
            "por_causa_baja": por_causa,
            "llamadas_proveedor": llamadas_proveedor,
            "llamadas_ocr": llamadas_ocr,
            "cache_hits_extraccion": cache_hits_extraccion,
            "cache_hits_ocr": cache_hits_ocr,
            "documentos": [
                {
                    "documento_id": item.documento.id,
                    "tipo": item.tipo.value,
                    "extraido": item.tipo is not TipoDocumento.OTRO,
                    "cantidad_campos": len(item.campos),
                    "llamada_proveedor": item.llamada_proveedor,
                    "cache_extraccion": item.cache_extraccion,
                    "llamada_ocr": item.llamada_ocr,
                    "cache_ocr": item.cache_ocr,
                    "campos_ignorados": item.campos_ignorados,
                }
                for item in resultados
            ],
            "motivos": [motivo for item in resultados for motivo in item.motivos],
        }
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        with self._db.transaccion() as con:
            for item in resultados:
                guardar_campos_documento(
                    con,
                    legajo_id=legajo_id,
                    documento_id=item.documento.id,
                    resultados=item.campos,
                    momento_txt=momento_txt,
                )
                if item.tipo is TipoDocumento.OTRO:
                    continue
                self._auditoria.registrar(
                    legajo_id,
                    "documento_extraido",
                    ACTOR_SISTEMA,
                    {
                        "paso": NombrePaso.EXTRACCION.value,
                        "documento_id": item.documento.id,
                        "sha256": item.documento.sha256,
                        "tipo": item.tipo.value,
                        "proveedor": self._proveedor.nombre,
                        "modelo": self._proveedor.modelo_extraccion,
                        "version_prompt": self._proveedor.version_prompt_extraccion,
                        "motor_ocr": None if self._ocr is None else self._ocr.nombre,
                        "version_ocr": None if self._ocr is None else self._ocr.version,
                        "cantidad_campos": len(item.campos),
                        "llamada_proveedor": item.llamada_proveedor,
                        "cache_extraccion": item.cache_extraccion,
                        "llamada_ocr": item.llamada_ocr,
                        "cache_ocr": item.cache_ocr,
                        "trace_id": None,
                    },
                )
            con.execute(
                "UPDATE pasos SET estado = ?, terminado_en = ?, error_json = NULL, "
                "resultado_json = ?, actualizado_en = ? WHERE legajo_id = ? AND paso = ?",
                (
                    EstadoPaso.COMPLETADO.value,
                    momento_txt,
                    serializar_canonico(resultado_paso),
                    momento_txt,
                    legajo_id,
                    NombrePaso.EXTRACCION.value,
                ),
            )
            self._auditoria.registrar(
                legajo_id,
                "paso_completado",
                ACTOR_SISTEMA,
                {
                    "paso": NombrePaso.EXTRACCION.value,
                    "estado": EstadoPaso.COMPLETADO.value,
                    "version_paso": version,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "cantidad_documentos": len(resultados),
                    "cantidad_documentos_extraidos": len(documentos_extraidos),
                    "cantidad_campos": len(campos_todos),
                    "por_confianza": por_confianza,
                    "por_causa_baja": por_causa,
                    "llamadas_proveedor": llamadas_proveedor,
                    "llamadas_ocr": llamadas_ocr,
                    "cache_hits_extraccion": cache_hits_extraccion,
                    "cache_hits_ocr": cache_hits_ocr,
                    "trace_id": None,
                },
            )
            con.execute(
                "UPDATE legajos SET actualizado_en = ? WHERE id = ?",
                (momento_txt, legajo_id),
            )
        logger.info(
            "paso_completado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": NombrePaso.EXTRACCION.value,
                    "intento": intento,
                    "cantidad_documentos": len(resultados),
                    "cantidad_campos": len(campos_todos),
                    "por_confianza": por_confianza,
                    "por_causa_baja": por_causa,
                    "llamadas_proveedor": llamadas_proveedor,
                    "llamadas_ocr": llamadas_ocr,
                }
            },
        )

    def _error_saneado(self, exc: Exception) -> ErrorPaso:
        if isinstance(exc, ErrorProveedor):
            return ErrorPaso(
                codigo=exc.codigo,
                mensaje=exc.mensaje,
                transitorio=exc.transitorio,
                cobro_confirmado=exc.cobro_confirmado,
            )
        if isinstance(exc, ErrorOcr):
            return ErrorPaso(
                codigo=exc.codigo,
                mensaje=exc.mensaje,
                transitorio=exc.transitorio,
                cobro_confirmado=False,
            )
        if isinstance(exc, ErrorDominio):
            return ErrorPaso(
                codigo=exc.codigo,
                mensaje=exc.mensaje,
                transitorio=False,
                cobro_confirmado=False,
            )
        logger.error(
            "error_inesperado_en_paso",
            extra={"datos": {"tipo": type(exc).__name__}},
        )
        return ErrorPaso(
            codigo="error_interno_paso",
            mensaje="El Paso falló por un error interno.",
            transitorio=False,
            cobro_confirmado=False,
        )

    def _registrar_fallo(
        self,
        *,
        legajo_id: str,
        paso: NombrePaso,
        version: str,
        hash_entradas: str,
        intento: int,
        exc: Exception,
    ) -> None:
        error = self._error_saneado(exc)
        error_json = error.model_dump(mode="json")
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        with self._db.transaccion() as con:
            con.execute(
                "UPDATE pasos SET estado = ?, terminado_en = ?, error_json = ?, "
                "resultado_json = NULL, actualizado_en = ? WHERE legajo_id = ? AND paso = ?",
                (
                    EstadoPaso.FALLIDO.value,
                    momento_txt,
                    serializar_canonico(error_json),
                    momento_txt,
                    legajo_id,
                    paso.value,
                ),
            )
            con.execute(
                "UPDATE legajos SET estado = ?, actualizado_en = ? WHERE id = ?",
                (EstadoLegajo.ERROR_PROCESAMIENTO.value, momento_txt, legajo_id),
            )
            self._auditoria.registrar(
                legajo_id,
                "paso_fallido",
                ACTOR_SISTEMA,
                {
                    "paso": paso.value,
                    "version_paso": version,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "error": error_json,
                    "trace_id": None,
                },
            )
        logger.warning(
            "paso_fallido",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": paso.value,
                    "intento": intento,
                    "codigo_error": error.codigo,
                }
            },
        )
