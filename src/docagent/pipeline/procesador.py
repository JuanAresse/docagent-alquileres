"""Procesador de Legajos: runner idempotente y reanudable de Pasos (ADR 0006).

Interfaz pública:
- ``procesar(legajo_id) -> EstadoLegajo``: valida el estado del Legajo
  (``ingresado``, ``en_procesamiento`` o ``error_procesamiento``; 409
  ``transicion_invalida`` en cualquier otro sin modificar nada), registra los
  Pasos pendientes y ejecuta en orden los Pasos implementados que no estén
  ``completado`` con la misma clave de idempotencia.
- ``pasos(legajo_id) -> list[Paso]``.

Los Pasos implementados son **Clasificación**, **Extracción** y
**Verificación**; al completar Verificación el Legajo sale de
``en_procesamiento`` hacia ``listo_para_aprobacion`` (sin Excepciones abiertas)
o ``requiere_revision`` (con al menos una).

- Clasificación persiste por Documento la caché de la propuesta del Proveedor
  (con su uso) y la fila de ``uso_proveedor`` en una transacción antes de
  continuar con el siguiente, de modo que un fallo a mitad del Paso no pierde
  lo ya pagado y el reintento no repite llamadas cacheadas; al completar todos
  los Documentos guarda las Clasificaciones, completa el Paso y registra
  Auditoría en una sola transacción.
- Extracción persiste por Documento la caché de la propuesta del Proveedor (con
  su uso) y la del texto OCR antes de continuar con el siguiente Documento, de
  modo que un fallo no pierde lo ya pagado; al completar todos los Documentos
  guarda los Campos extraídos (UPSERT), completa el Paso, registra Auditoría y
  actualiza el Legajo en una sola transacción.
- Verificación corre el Verificador puro sobre Documentos, Clasificaciones,
  Campos extraídos, Fecha de referencia y waivers activos; en una sola
  transacción persiste Hallazgos y Excepciones del intento, supera las
  Excepciones abiertas de intentos anteriores, completa el Paso, registra
  Auditoría y actualiza el Estado del legajo.
- ``reverificar(legajo_id)`` re-ejecuta los Pasos cuya clave cambió para un
  Legajo ya verificado (``requiere_revision`` o ``listo_para_aprobacion``); es
  el punto de entrada que usa la resolución humana (ticket 06).
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from docagent.almacen import AlmacenContenido
from docagent.auditoria import Auditoria
from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.db.dialecto import es_postgres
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
    obtener_campos_extraidos,
)
from docagent.ingreso import (
    Documento,
    documentos_de_legajo,
    obtener_legajo,
)
from docagent.observabilidad import trace_id_actual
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
    guardar_cache_clasificacion,
    leer_cache_clasificacion,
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
from docagent.verificacion.config import ConfigReglas
from docagent.verificacion.modelos import (
    CampoHecho,
    DocumentoHecho,
    EvidenciaHecho,
    Hallazgo,
    Hechos,
    WaiverActivo,
)
from docagent.verificacion.repositorio import (
    obtener_excepciones_abiertas,
    obtener_waivers_activos,
    persistir_pasada,
)
from docagent.verificacion.verificador import verificar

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

ESTADOS_REVERIFICABLES: frozenset[EstadoLegajo] = frozenset(
    {
        EstadoLegajo.REQUIERE_REVISION,
        EstadoLegajo.LISTO_PARA_APROBACION,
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
    llamada_proveedor: bool
    cache_clasificacion: bool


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
        config_reglas: ConfigReglas | None = None,
        presupuesto_usd_legajo: Decimal = Decimal("0.25"),
    ) -> None:
        presupuesto = Decimal(presupuesto_usd_legajo)
        if not presupuesto.is_finite() or presupuesto <= 0:
            raise ValueError("El presupuesto por legajo debe ser un monto decimal mayor que cero.")
        self._db = db
        self._auditoria = auditoria
        self._proveedor = proveedor
        self._reloj = reloj
        self._data_dir = Path(data_dir)
        self._almacen = AlmacenContenido(self._data_dir)
        self._operador = operador
        self._ocr = ocr
        self._config_reglas = config_reglas if config_reglas is not None else ConfigReglas()
        self._presupuesto_legajo = presupuesto

    @property
    def proveedor(self) -> Proveedor:
        return self._proveedor

    @property
    def auditoria(self) -> Auditoria:
        return self._auditoria

    @property
    def operador(self) -> str:
        return self._operador

    def con_proveedor(self, proveedor: Proveedor) -> Procesador:
        """Copia el Procesador con otro Proveedor (wrapper de presupuesto durable).

        Se usa una copia superficial para preservar subclases de test/extensiones
        que sobrescriban métodos (p. ej. fallos simulados).
        """
        clon = copy.copy(self)
        clon._proveedor = proveedor
        return clon

    def _hook_confirmar_uso(self) -> Callable[..., None] | None:
        """Hook de liquidación del wrapper durable, si el Proveedor lo expone."""
        metodo = getattr(self._proveedor, "confirmar_uso_en_transaccion", None)
        if callable(metodo):
            return cast(Callable[..., None], metodo)
        return None

    # ------------------------------------------------------------------ API

    def procesar(self, legajo_id: str) -> EstadoLegajo:
        """Ejecuta o reanuda el pipeline y devuelve el Estado del legajo resultante."""
        self.preparar_procesamiento(legajo_id)
        self._ejecutar_pasos(legajo_id)
        return obtener_legajo(self._db, legajo_id).estado

    def validar_procesable(self, legajo_id: str) -> EstadoLegajo:
        """Valida que el Legajo exista y esté en un Estado procesable (409 si no)."""
        legajo = obtener_legajo(self._db, legajo_id)
        self._validar_estado(legajo.estado)
        return legajo.estado

    def preparar_procesamiento(
        self,
        legajo_id: str,
        *,
        estados_permitidos: frozenset[EstadoLegajo] = ESTADOS_PROCESABLES,
    ) -> None:
        """Valida el estado y prepara el Legajo (en_procesamiento + Pasos faltantes)."""
        legajo = obtener_legajo(self._db, legajo_id)
        self._validar_estado(legajo.estado, estados_permitidos)
        self._preparar(legajo_id, estados_permitidos=estados_permitidos)

    def siguiente_paso(self, legajo_id: str) -> NombrePaso | None:
        """Primer Paso implementado no completado con su clave vigente, o ``None``."""
        obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
        existentes = {paso.paso: paso for paso in obtener_pasos(self._db, legajo_id)}
        for paso in self._pasos_implementados():
            version, hash_entradas = claves[paso]
            existente = existentes.get(paso)
            if (
                existente is not None
                and existente.estado is EstadoPaso.COMPLETADO
                and existente.version_paso == version
                and existente.hash_entradas == hash_entradas
            ):
                continue
            return paso
        return None

    def ejecutar_paso(
        self,
        legajo_id: str,
        paso: NombrePaso,
        *,
        al_confirmar: Callable[[Conexion], None] | None = None,
        al_iniciar: Callable[[Conexion], None] | None = None,
    ) -> None:
        """Ejecuta UN Paso propagando cualquier excepción (el llamador decide).

        ``al_confirmar`` (si se da) se invoca dentro de la misma transacción que
        completa el Paso (resultado, estado del Legajo y Auditoría), para que el
        worker durable avance tarea e intento atómicamente con fencing.
        ``al_iniciar`` (si se da) se invoca dentro de la transacción que marca el
        Paso ``en_curso`` e incrementa ``Paso.intento``; el worker durable lo usa
        para asociar el intento de tarea y marcar el inicio del Paso en la misma
        transacción (sin ventana de crash entre asociación e incremento).
        """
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
            if paso is NombrePaso.VERIFICACION:
                self._sincronizar_estado_final(legajo_id)
            return

        intento = (existente.intento if existente is not None else 0) + 1
        self._marcar_en_curso(
            legajo_id=legajo_id,
            paso=paso,
            existente=existente,
            version=version,
            hash_entradas=hash_entradas,
            intento=intento,
            al_iniciar=al_iniciar,
        )
        if paso is NombrePaso.CLASIFICACION:
            resultados = self._clasificar(legajo_id, documentos)
            self._completar_clasificacion(
                legajo_id=legajo_id,
                version=version,
                hash_entradas=hash_entradas,
                intento=intento,
                resultados=resultados,
                al_confirmar=al_confirmar,
            )
        elif paso is NombrePaso.EXTRACCION:
            extraidos = self._extraer(legajo_id, documentos, clasificaciones)
            self._completar_extraccion(
                legajo_id=legajo_id,
                version=version,
                hash_entradas=hash_entradas,
                intento=intento,
                resultados=extraidos,
                al_confirmar=al_confirmar,
            )
        elif paso is NombrePaso.VERIFICACION:
            hallazgos = self._verificar(legajo_id, documentos, clasificaciones)
            self._completar_verificacion(
                legajo_id=legajo_id,
                version=version,
                hash_entradas=hash_entradas,
                intento=intento,
                hallazgos=hallazgos,
                al_confirmar=al_confirmar,
            )
        else:
            raise ErrorDominio(
                f"El Paso '{paso.value}' no está implementado por el Procesador.",
                codigo="paso_no_implementado",
            )
        self._refrescar_pendientes(legajo_id)

    def error_saneado(self, exc: Exception) -> ErrorPaso:
        """Versión pública del saneo de errores de Paso (sin valores personales)."""
        return self._error_saneado(exc)

    def sincronizar_estado_final(self, legajo_id: str) -> None:
        """Fija el Estado final si el Legajo quedó ``en_procesamiento`` tras Verificación."""
        self._sincronizar_estado_final(legajo_id)

    def registrar_fallo_paso(
        self,
        legajo_id: str,
        paso: NombrePaso,
        exc: Exception,
        *,
        al_confirmar: Callable[[Conexion], None] | None = None,
    ) -> None:
        """Marca el Paso como fallido y el Legajo en ``error_procesamiento``.

        Se usa desde el worker en una transacción con fencing: lee la versión,
        hash e intento persistidos por ``_marcar_en_curso`` dentro de la misma
        transacción externa.
        """
        with self._db.transaccion() as con:
            fila = con.execute(
                "SELECT version_paso, hash_entradas, intento FROM pasos "
                "WHERE legajo_id = ? AND paso = ?",
                (legajo_id, paso.value),
            ).fetchone()
            if fila is None:
                raise ErrorNoEncontrado(
                    "El Paso no existe en el legajo.", codigo="paso_no_encontrado"
                )
            self._registrar_fallo(
                legajo_id=legajo_id,
                paso=paso,
                version=str(fila["version_paso"]),
                hash_entradas=str(fila["hash_entradas"]),
                intento=int(fila["intento"]),
                exc=exc,
                al_confirmar=al_confirmar,
            )

    def registrar_reintento_programado(
        self,
        legajo_id: str,
        *,
        paso: NombrePaso,
        intento_paso: int,
        intento_tarea: int,
        tarea_id: int,
        codigo_error: str,
        transitorio: bool,
        cobro_confirmado: bool,
        disponible_en: datetime,
    ) -> None:
        """Audita ``reintento_programado`` vía la interfaz de Auditoría de P3.

        Se llama dentro de la transacción con fencing que deja la tarea
        ``en_cola``; el payload no lleva PII y el ``trace_id`` lo completa el
        hook de Auditoría del intento actual.
        """
        self._auditoria.registrar(
            legajo_id,
            "reintento_programado",
            ACTOR_SISTEMA,
            {
                "paso": paso.value,
                "intento": intento_paso,
                "intento_tarea": intento_tarea,
                "tarea_id": tarea_id,
                "codigo_error": codigo_error,
                "transitorio": transitorio,
                "cobro_confirmado": cobro_confirmado,
                "disponible_en": formatear_utc(disponible_en),
                "trace_id": None,
            },
        )

    def registrar_presupuesto_denegado(
        self,
        legajo_id: str,
        *,
        paso: NombrePaso,
        intento_paso: int,
        intento_tarea: int,
        tarea_id: int,
        limite_usd: str | None,
        comprometido_usd: str | None,
        estimado_usd: str | None,
    ) -> None:
        """Audita ``presupuesto_denegado`` dentro de la tx de fallo (sin PII)."""
        self._auditoria.registrar(
            legajo_id,
            "presupuesto_denegado",
            ACTOR_SISTEMA,
            {
                "paso": paso.value,
                "intento": intento_paso,
                "intento_tarea": intento_tarea,
                "tarea_id": tarea_id,
                "limite_usd": limite_usd,
                "comprometido_usd": comprometido_usd,
                "estimado_usd": estimado_usd,
                "trace_id": None,
            },
        )

    def pasos(self, legajo_id: str) -> list[Paso]:
        """Pasos persistidos del Legajo en orden del pipeline."""
        obtener_legajo(self._db, legajo_id)
        return obtener_pasos(self._db, legajo_id)

    def pasos_vigentes(self, legajo_id: str) -> bool:
        """True si Recepción, Clasificación, Extracción y Verificación están completados vigentes.

        Se exige que cada Paso tenga estado ``completado`` y la versión y clave
        de entradas vigentes según el estado actual del Legajo; lo usa la
        aprobación humana (ticket 07) como compuerta previa al Snapshot.
        """
        obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
        existentes = {paso.paso: paso for paso in obtener_pasos(self._db, legajo_id)}
        for paso in (NombrePaso.RECEPCION, *self._pasos_implementados()):
            version, hash_entradas = claves[paso]
            existente = existentes.get(paso)
            if (
                existente is None
                or existente.estado is not EstadoPaso.COMPLETADO
                or existente.version_paso != version
                or existente.hash_entradas != hash_entradas
            ):
                return False
        return True

    def pasos_pendientes_reverificacion(self, legajo_id: str) -> tuple[NombrePaso, ...]:
        """Pasos implementados que ``reverificar`` re-ejecutaría por estado o clave no vigente."""
        obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
        existentes = {paso.paso: paso for paso in obtener_pasos(self._db, legajo_id)}
        pendientes: list[NombrePaso] = []
        for paso in self._pasos_implementados():
            version, hash_entradas = claves[paso]
            existente = existentes.get(paso)
            if (
                existente is None
                or existente.estado is not EstadoPaso.COMPLETADO
                or existente.version_paso != version
                or existente.hash_entradas != hash_entradas
            ):
                pendientes.append(paso)
        return tuple(pendientes)

    def reverificacion_requiere_pasos_pagos(self, legajo_id: str) -> bool:
        """True si re-verificar ejecutaría Clasificación o Extracción (llamadas pagas)."""
        return any(
            paso in {NombrePaso.CLASIFICACION, NombrePaso.EXTRACCION}
            for paso in self.pasos_pendientes_reverificacion(legajo_id)
        )

    def reverificar(self, legajo_id: str) -> EstadoLegajo:
        """Re-ejecuta los Pasos cuya clave cambió sobre un Legajo ya verificado.

        Pensado para la resolución humana (ticket 06): acepta Legajos en
        ``requiere_revision`` o ``listo_para_aprobacion``. Si ningún Paso
        implementado cambió su clave (configuración de reglas, waivers, campos,
        proveedor, etc.), no modifica nada y devuelve el Estado actual. Si algo
        cambió, corre una nueva pasada (intento+1 en Verificación), supera las
        Excepciones abiertas anteriores y deja el Legajo en el Estado final que
        corresponda.
        """
        legajo = obtener_legajo(self._db, legajo_id)
        self._validar_estado(legajo.estado, ESTADOS_REVERIFICABLES)
        if self._pasos_vigentes(legajo_id):
            return legajo.estado
        self.preparar_procesamiento(
            legajo_id, estados_permitidos=ESTADOS_REVERIFICABLES
        )
        self._ejecutar_pasos(legajo_id)
        return obtener_legajo(self._db, legajo_id).estado

    # ------------------------------------------------------------- internos

    def _validar_estado(
        self,
        estado: EstadoLegajo,
        permitidos: frozenset[EstadoLegajo] = ESTADOS_PROCESABLES,
    ) -> None:
        if estado not in permitidos:
            raise ErrorConflicto(
                f"El legajo no se puede procesar en estado '{estado.value}'.",
                codigo=CODIGO_TRANSICION_INVALIDA,
            )

    def _pasos_vigentes(self, legajo_id: str) -> bool:
        """True si todos los Pasos implementados están completados con la clave vigente."""
        obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
        existentes = {paso.paso: paso for paso in obtener_pasos(self._db, legajo_id)}
        for paso in self._pasos_implementados():
            version, hash_entradas = claves[paso]
            existente = existentes.get(paso)
            if (
                existente is None
                or existente.estado is not EstadoPaso.COMPLETADO
                or existente.version_paso != version
                or existente.hash_entradas != hash_entradas
            ):
                return False
        return True

    def _pasos_implementados(self) -> tuple[NombrePaso, ...]:
        return (NombrePaso.CLASIFICACION, NombrePaso.EXTRACCION, NombrePaso.VERIFICACION)

    def _claves_de_entrada(
        self,
        legajo_id: str,
        documentos: list[Documento],
        clasificaciones: dict[int, ClasificacionDocumento],
    ) -> dict[NombrePaso, tuple[str, str]]:
        legajo = obtener_legajo(self._db, legajo_id)
        campos = obtener_campos_extraidos(self._db, legajo_id)
        waivers = obtener_waivers_activos(self._db, legajo_id)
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
                hash_entradas_verificacion(
                    documentos,
                    clasificaciones,
                    campos,
                    legajo.fecha_referencia,
                    self._config_reglas,
                    waivers,
                ),
            ),
        }

    def _preparar(
        self,
        legajo_id: str,
        *,
        estados_permitidos: frozenset[EstadoLegajo] = ESTADOS_PROCESABLES,
    ) -> None:
        """Pasa el Legajo a ``en_procesamiento`` y registra los Pasos faltantes."""
        legajo = obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        pasos_actuales = {paso.paso: paso for paso in obtener_pasos(self._db, legajo_id)}
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)

        with self._db.transaccion() as con:
            sufijo = " FOR UPDATE" if es_postgres(con) else ""
            fila = con.execute(
                f"SELECT estado FROM legajos WHERE id = ?{sufijo}", (legajo_id,)
            ).fetchone()
            if fila is None:
                raise ErrorNoEncontrado(
                    "El legajo no existe.", codigo="legajo_no_encontrado"
                )
            estado_actual = EstadoLegajo(str(fila["estado"]))
            self._validar_estado(estado_actual, estados_permitidos)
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
        con: Conexion,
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
        while True:
            paso = self.siguiente_paso(legajo_id)
            if paso is None:
                break
            version, hash_entradas, intento = self._contexto_paso(legajo_id, paso)
            try:
                self.ejecutar_paso(legajo_id, paso)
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
        self._sincronizar_estado_final(legajo_id)

    def _contexto_paso(self, legajo_id: str, paso: NombrePaso) -> tuple[str, str, int]:
        obtener_legajo(self._db, legajo_id)
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
        version, hash_entradas = claves[paso]
        existente = next(
            (item for item in obtener_pasos(self._db, legajo_id) if item.paso is paso),
            None,
        )
        intento = (existente.intento if existente is not None else 0) + 1
        return version, hash_entradas, intento

    def _refrescar_pendientes(self, legajo_id: str) -> None:
        """Actualiza versión y hash de entradas de los Pasos aún ``pendiente``.

        Así el detalle refleja las entradas vigentes tras completar un Paso
        anterior y una segunda llamada a ``procesar`` no cambia nada.
        """
        pasos = obtener_pasos(self._db, legajo_id)
        if not any(paso.estado is EstadoPaso.PENDIENTE for paso in pasos):
            return
        documentos = documentos_de_legajo(self._db, legajo_id)
        clasificaciones = obtener_clasificaciones(self._db, legajo_id)
        claves = self._claves_de_entrada(legajo_id, documentos, clasificaciones)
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
        al_iniciar: Callable[[Conexion], None] | None = None,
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
            if al_iniciar is not None:
                al_iniciar(con)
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

    def _verificar_presupuesto_legajo(self, legajo_id: str) -> None:
        """Guardia de presupuesto por Legajo antes de llamar al Proveedor.

        Suma el costo real persistido en ``uso_proveedor`` del Legajo (cada
        llamada confirmada en Clasificación y Extracción se persiste antes de
        seguir con el siguiente Documento). Si el acumulado ya alcanzó el tope,
        no se hace la llamada: el Paso falla con ``presupuesto_excedido``.
        """
        acumulado = self._costo_legajo_usd(legajo_id)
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
        """Clasifica cada Documento con caché y uso persistidos por Documento.

        Clave de caché: ``(sha256, proveedor, modelo, version_prompt)``. Una
        llamada real persiste su propuesta y su fila en ``uso_proveedor`` en la
        misma transacción antes de continuar con el siguiente Documento: un
        fallo posterior no pierde lo ya pagado y el reintento no repite
        llamadas. Un Documento con el mismo hash en otro Legajo reutiliza la
        caché sin nuevo costo ni fila de uso.
        """
        resultados: list[_ResultadoClasificacion] = []
        proveedor = self._proveedor.nombre
        modelo = self._proveedor.modelo_clasificacion
        version_prompt = self._proveedor.version_prompt_clasificacion
        confirmar_uso = self._hook_confirmar_uso()
        presupuesto_durable = confirmar_uso is not None
        for documento in documentos:
            cache = leer_cache_clasificacion(
                self._db,
                sha256=documento.sha256,
                proveedor=proveedor,
                modelo=modelo,
                version_prompt=version_prompt,
            )
            if cache is not None:
                resultados.append(
                    _ResultadoClasificacion(
                        documento=documento,
                        resultado=cache,
                        llamada_proveedor=False,
                        cache_clasificacion=True,
                    )
                )
                continue
            if not presupuesto_durable:
                self._verificar_presupuesto_legajo(legajo_id)
            resultado = self._proveedor.clasificar(self._entrada_de(documento))
            momento_txt = formatear_utc(asegurar_utc(self._reloj()))
            # Transacción con fencing (guardia del worker) que persiste el cache
            # del Documento, liquida la reserva de presupuesto e inserta el uso.
            with self._db.transaccion() as con:
                guardar_cache_clasificacion(
                    con,
                    sha256=documento.sha256,
                    proveedor=proveedor,
                    modelo=modelo,
                    version_prompt=version_prompt,
                    resultado=resultado,
                    creado_en=momento_txt,
                )
                if confirmar_uso is not None:
                    confirmar_uso(
                        con,
                        resultado,
                        paso=NombrePaso.CLASIFICACION,
                        documento_id=documento.id,
                        momento_txt=momento_txt,
                    )
                else:
                    self._insertar_uso_proveedor(
                        con,
                        legajo_id=legajo_id,
                        paso=NombrePaso.CLASIFICACION,
                        documento_id=documento.id,
                        uso=resultado.uso,
                        momento_txt=momento_txt,
                    )
            resultados.append(
                _ResultadoClasificacion(
                    documento=documento,
                    resultado=resultado,
                    llamada_proveedor=True,
                    cache_clasificacion=False,
                )
            )
        return resultados

    def _completar_clasificacion(
        self,
        *,
        legajo_id: str,
        version: str,
        hash_entradas: str,
        intento: int,
        resultados: list[_ResultadoClasificacion],
        al_confirmar: Callable[[Conexion], None] | None = None,
    ) -> None:
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        llamadas_proveedor = sum(1 for item in resultados if item.llamada_proveedor)
        cache_hits_clasificacion = sum(
            1 for item in resultados if item.cache_clasificacion
        )
        resultado_paso: dict[str, Any] = {
            "cantidad_documentos": len(resultados),
            "cantidad_llamadas": llamadas_proveedor,
            "llamadas_proveedor": llamadas_proveedor,
            "cache_hits_clasificacion": cache_hits_clasificacion,
            "clasificaciones": [
                {
                    "documento_id": item.documento.id,
                    "tipo": item.resultado.propuesta.tipo.value,
                    "calidad": item.resultado.propuesta.calidad.value,
                    "confianza": item.resultado.propuesta.confianza.value,
                    "llamada_proveedor": item.llamada_proveedor,
                    "cache_clasificacion": item.cache_clasificacion,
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
                        "llamada_proveedor": item.llamada_proveedor,
                        "cache_clasificacion": item.cache_clasificacion,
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
                    "cantidad_llamadas": llamadas_proveedor,
                    "llamadas_proveedor": llamadas_proveedor,
                    "cache_hits_clasificacion": cache_hits_clasificacion,
                    "trace_id": None,
                },
            )
            con.execute(
                "UPDATE legajos SET actualizado_en = ? WHERE id = ?",
                (momento_txt, legajo_id),
            )
            if al_confirmar is not None:
                al_confirmar(con)
        logger.info(
            "paso_completado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": NombrePaso.CLASIFICACION.value,
                    "intento": intento,
                    "cantidad_documentos": len(resultados),
                    "cantidad_llamadas": llamadas_proveedor,
                    "cache_hits_clasificacion": cache_hits_clasificacion,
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

    def _insertar_uso_proveedor(
        self,
        con: Conexion,
        *,
        legajo_id: str,
        paso: NombrePaso,
        documento_id: int,
        uso: UsoProveedor,
        momento_txt: str,
    ) -> None:
        con.execute(
            "INSERT INTO uso_proveedor (legajo_id, paso, documento_id, proveedor, "
            "modelo, version_prompt, tokens_entrada, tokens_salida, "
            "costo_estimado_usd, latencia_ms, trace_id, creado_en) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                legajo_id,
                paso.value,
                documento_id,
                uso.proveedor,
                uso.modelo,
                uso.version_prompt,
                uso.tokens_entrada,
                uso.tokens_salida,
                str(uso.costo_estimado_usd),
                uso.latencia_ms,
                trace_id_actual(),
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
        confirmar_uso = self._hook_confirmar_uso()
        presupuesto_durable = confirmar_uso is not None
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
                if not presupuesto_durable:
                    self._verificar_presupuesto_legajo(legajo_id)
                resultado_proveedor = self._proveedor.extraer(entrada, tipo)
                momento_txt = formatear_utc(asegurar_utc(self._reloj()))
                # Transacción con fencing que persiste el cache del Documento,
                # liquida la reserva de presupuesto e inserta el uso.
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
                    if confirmar_uso is not None:
                        confirmar_uso(
                            con,
                            resultado_proveedor,
                            paso=NombrePaso.EXTRACCION,
                            documento_id=documento.id,
                            momento_txt=momento_txt,
                        )
                    else:
                        self._insertar_uso_proveedor(
                            con,
                            legajo_id=legajo_id,
                            paso=NombrePaso.EXTRACCION,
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
        al_confirmar: Callable[[Conexion], None] | None = None,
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
            if al_confirmar is not None:
                al_confirmar(con)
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

    def _sincronizar_estado_final(self, legajo_id: str) -> None:
        """Si el Legajo quedó ``en_procesamiento`` con Verificación completa, fija el final."""
        legajo = obtener_legajo(self._db, legajo_id)
        if legajo.estado is not EstadoLegajo.EN_PROCESAMIENTO:
            return
        abiertas = obtener_excepciones_abiertas(self._db, legajo_id)
        estado_final = (
            EstadoLegajo.LISTO_PARA_APROBACION
            if not abiertas
            else EstadoLegajo.REQUIERE_REVISION
        )
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        with self._db.transaccion() as con:
            con.execute(
                "UPDATE legajos SET estado = ?, actualizado_en = ? WHERE id = ?",
                (estado_final.value, momento_txt, legajo_id),
            )

    def _verificar(
        self,
        legajo_id: str,
        documentos: list[Documento],
        clasificaciones: dict[int, ClasificacionDocumento],
    ) -> list[Hallazgo]:
        """Arma los Hechos puros (Documentos, Clasificaciones y Campos) y corre el Verificador."""
        legajo = obtener_legajo(self._db, legajo_id)
        campos_por_documento: dict[int, dict[str, CampoHecho]] = {
            documento.id: {} for documento in documentos
        }
        for campo in obtener_campos_extraidos(self._db, legajo_id):
            destino = campos_por_documento.get(campo.documento_id)
            if destino is None:
                continue
            evidencia = (
                None
                if campo.evidencia is None
                else EvidenciaHecho(
                    pagina=campo.evidencia.pagina,
                    fragmento=campo.evidencia.fragmento,
                    bbox=campo.evidencia.bbox,
                )
            )
            destino[campo.campo] = CampoHecho(
                valor=campo.valor,
                confianza=campo.confianza,
                origen=campo.origen,
                causa_baja=campo.causa_baja,
                candidatos=campo.candidatos,
                evidencia=evidencia,
            )
        documentos_hecho: list[DocumentoHecho] = []
        for documento in sorted(documentos, key=lambda item: item.id):
            clasificacion = clasificaciones.get(documento.id)
            if clasificacion is None:
                raise ErrorDominio(
                    "El documento no tiene Clasificación persistida.",
                    codigo="documento_sin_clasificar",
                )
            documentos_hecho.append(
                DocumentoHecho(
                    id=documento.id,
                    tipo=clasificacion.tipo,
                    calidad=clasificacion.calidad,
                    confianza_clasificacion=clasificacion.confianza,
                    campos=campos_por_documento[documento.id],
                )
            )
        hechos = Hechos(documentos=documentos_hecho)
        waivers: list[WaiverActivo] = obtener_waivers_activos(self._db, legajo_id)
        return verificar(hechos, self._config_reglas, legajo.fecha_referencia, waivers)

    def _completar_verificacion(
        self,
        *,
        legajo_id: str,
        version: str,
        hash_entradas: str,
        intento: int,
        hallazgos: list[Hallazgo],
        al_confirmar: Callable[[Conexion], None] | None = None,
    ) -> None:
        """Persiste la pasada, completa el Paso, actualiza el Legajo y audita en una transacción."""
        momento_txt = formatear_utc(asegurar_utc(self._reloj()))
        por_resultado: dict[str, int] = {
            "conforme": 0,
            "discrepancia": 0,
            "no_verificable": 0,
        }
        por_regla: dict[str, str] = {}
        for hallazgo in hallazgos:
            por_resultado[hallazgo.resultado.value] += 1
            por_regla[hallazgo.regla_id] = hallazgo.resultado.value
        version_reglas = self._config_reglas.version
        parametros_reglas = self._config_reglas.parametros_canonicos()
        with self._db.transaccion() as con:
            pasada = persistir_pasada(
                con,
                legajo_id=legajo_id,
                intento=intento,
                version_reglas=version_reglas,
                hallazgos=hallazgos,
                momento_txt=momento_txt,
            )
            excepciones_abiertas = len(pasada.excepciones)
            estado_final = (
                EstadoLegajo.LISTO_PARA_APROBACION
                if excepciones_abiertas == 0
                else EstadoLegajo.REQUIERE_REVISION
            )
            waivers_aplicados = [
                hallazgo.regla_id
                for hallazgo in pasada.hallazgos
                if hallazgo.waiver_aplicado
            ]
            resultado_paso: dict[str, Any] = {
                "version_reglas": version_reglas,
                "parametros_reglas": parametros_reglas,
                "cantidad_hallazgos": len(pasada.hallazgos),
                "por_resultado": por_resultado,
                "por_regla": por_regla,
                "excepciones_abiertas": excepciones_abiertas,
                "waivers_aplicados": waivers_aplicados,
            }
            con.execute(
                "UPDATE pasos SET estado = ?, terminado_en = ?, error_json = NULL, "
                "resultado_json = ?, actualizado_en = ? WHERE legajo_id = ? AND paso = ?",
                (
                    EstadoPaso.COMPLETADO.value,
                    momento_txt,
                    serializar_canonico(resultado_paso),
                    momento_txt,
                    legajo_id,
                    NombrePaso.VERIFICACION.value,
                ),
            )
            con.execute(
                "UPDATE legajos SET estado = ?, actualizado_en = ? WHERE id = ?",
                (estado_final.value, momento_txt, legajo_id),
            )
            self._auditoria.registrar(
                legajo_id,
                "paso_completado",
                ACTOR_SISTEMA,
                {
                    "paso": NombrePaso.VERIFICACION.value,
                    "estado": EstadoPaso.COMPLETADO.value,
                    "version_paso": version,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "version_reglas": version_reglas,
                    "parametros_reglas": parametros_reglas,
                    "cantidad_hallazgos": len(pasada.hallazgos),
                    "por_resultado": por_resultado,
                    "por_regla": por_regla,
                    "excepciones_abiertas": excepciones_abiertas,
                    "waivers_aplicados": waivers_aplicados,
                    "estado_legajo": estado_final.value,
                    "trace_id": None,
                },
            )
            hallazgo_por_id = {hallazgo.id: hallazgo for hallazgo in pasada.hallazgos}
            for excepcion in pasada.excepciones:
                hallazgo = hallazgo_por_id[excepcion.hallazgo_id]
                self._auditoria.registrar(
                    legajo_id,
                    "excepcion_abierta",
                    ACTOR_SISTEMA,
                    {
                        "excepcion_id": excepcion.id,
                        "hallazgo_id": excepcion.hallazgo_id,
                        "regla_id": excepcion.regla_id,
                        "version_reglas": excepcion.version_reglas,
                        "intento": excepcion.intento,
                        "resultado": hallazgo.resultado.value,
                        "referencias": [ref.como_dict() for ref in excepcion.referencias],
                        "trace_id": None,
                    },
                )
            for hallazgo in pasada.hallazgos:
                if not hallazgo.waiver_aplicado:
                    continue
                self._auditoria.registrar(
                    legajo_id,
                    "waiver_aplicado",
                    ACTOR_SISTEMA,
                    {
                        "regla_id": hallazgo.regla_id,
                        "version_reglas": hallazgo.version_reglas,
                        "intento": intento,
                        "referencias": [ref.como_dict() for ref in hallazgo.referencias],
                        "trace_id": None,
                    },
                )
            if al_confirmar is not None:
                al_confirmar(con)
        logger.info(
            "paso_completado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": NombrePaso.VERIFICACION.value,
                    "intento": intento,
                    "version_reglas": version_reglas,
                    "por_resultado": por_resultado,
                    "excepciones_abiertas": excepciones_abiertas,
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
        al_confirmar: Callable[[Conexion], None] | None = None,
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
            if al_confirmar is not None:
                al_confirmar(con)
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
