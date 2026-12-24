"""Conexión con la API de Claude (Anthropic), compartida por los módulos de la plataforma.

Cada módulo usa su propia clave en el .env del servidor, para llevar el gasto por separado y poder apagar uno sin
tocar los demás: SECOP_API_KEY (revisión de procesos del SECOP), ASISTENTE_API_KEY (asistente del Coordinador TIC)…
La clave nunca va en el repositorio ni en un chat. REDACCION_API_KEY sigue en tickets/redaccion.py, solo para redactar.

Uso:

    from config import ia

    if ia.disponible("ASISTENTE_API_KEY"):
        try:
            r = ia.pedir("ASISTENTE_API_KEY", sistema="Eres…", mensajes=[{"role": "user", "content": "…"}],
                         modelo="claude-sonnet-5-5", max_tokens=4000)
        except ia.IANoDisponible as e:
            messages.error(request, str(e))  # mensaje claro, en español, para mostrar tal cual
        else:
            r.texto, r.tokens_entrada, r.tokens_salida

Con ``esquema`` (un JSON Schema) la respuesta llega validada y ya leída en ``r.datos``.
El tope diario lo lleva cada módulo con sus propios registros (ver ``tope_alcanzado``).
"""
import json
import logging
import os
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

MODELO_POR_DEFECTO = "claude-opus-5-5"
# Modelos que aceptan el respaldo del servidor: si un filtro de seguridad rechaza una solicitud legítima por error,
# el servidor la repite con otro modelo en lugar de devolver un rechazo.
CON_RESPALDO = ("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")


class IANoDisponible(Exception):
    """La consulta no se pudo hacer. El texto es un mensaje claro para mostrar a la persona."""


@dataclass
class Respuesta:
    texto: str
    modelo: str
    tokens_entrada: int = 0
    tokens_salida: int = 0
    datos: dict = field(default=None)  # solo con ``esquema``


def disponible(variable_clave):
    """True si la variable de entorno tiene clave y la librería «anthropic» está instalada."""
    if not os.environ.get(variable_clave, "").strip():
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def tope_alcanzado(usados_hoy, variable_tope, por_defecto):
    """(alcanzado, tope): compara lo que el módulo ya usó hoy con el tope de su variable de entorno."""
    try:
        tope = max(1, int(os.environ.get(variable_tope, "") or por_defecto))
    except ValueError:
        tope = por_defecto
    return usados_hoy >= tope, tope


def pedir(variable_clave, *, sistema, mensajes, modelo=None, max_tokens=16000, esfuerzo=None, esquema=None,
          timeout=600.0, quien="IA", herramientas=None):
    """Envía la consulta a Claude y devuelve una ``Respuesta``; lanza ``IANoDisponible`` con un mensaje claro.

    - ``sistema``: texto o lista de bloques (para marcar con cache_control lo que se repite).
    - ``mensajes``: lista de {"role", "content"} como en la API de Anthropic.
    - ``esfuerzo``: "low" | "medium" | "high" | "xhigh" | "max" (None = el del modelo).
    - ``esquema``: JSON Schema de la respuesta (objetos con additionalProperties false y todos los campos en required).
    - ``quien``: nombre del módulo para el registro de errores (p. ej. "SECOP", "Asistente TIC").
    - ``herramientas``: herramientas del servidor de Anthropic, p. ej. la búsqueda web (pico y placa).
    Usa streaming: sirve igual para respuestas cortas y para revisiones largas sin cortes por tiempo de espera.
    """
    if not disponible(variable_clave):
        raise IANoDisponible("La IA no está activada en el servidor para esta función. Avise a sistemas.")
    import anthropic

    cliente = anthropic.Anthropic(api_key=os.environ[variable_clave].strip(), timeout=timeout, max_retries=2)
    nombre_modelo = modelo or MODELO_POR_DEFECTO
    opciones = {}
    if nombre_modelo.startswith(CON_RESPALDO):
        opciones.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    config_salida = {}
    if esfuerzo:
        config_salida["effort"] = esfuerzo
    if esquema:
        config_salida["format"] = {"type": "json_schema", "schema": esquema}
    if config_salida:
        opciones["output_config"] = config_salida
    if herramientas:
        opciones["tools"] = herramientas
    mensajes = list(mensajes)
    try:
        for _ in range(4):  # con búsqueda web el servidor puede pausar el turno («pause_turn»): se continúa
            with cliente.beta.messages.stream(model=nombre_modelo, max_tokens=max_tokens, system=sistema,
                                              messages=mensajes, **opciones) as flujo:
                respuesta = flujo.get_final_message()
            if respuesta.stop_reason != "pause_turn":
                break
            mensajes = mensajes + [{"role": "assistant", "content": respuesta.content}]
    except anthropic.AuthenticationError:
        log.error("%s: la clave %s no es válida", quien, variable_clave)
        raise IANoDisponible("La clave del servicio de IA no es válida. Avise a sistemas.")
    except anthropic.BadRequestError as e:
        if "credit" in str(e).lower():
            log.error("%s: sin saldo en la cuenta de Anthropic", quien)
            raise IANoDisponible("Se acabó el saldo del servicio de IA. Avise a sistemas para recargarlo.")
        log.error("%s: solicitud rechazada: %s", quien, e)
        raise IANoDisponible("El servicio de IA no aceptó la solicitud. Avise a sistemas.")
    except anthropic.RateLimitError:
        raise IANoDisponible("El servicio de IA está ocupado. Intente en un minuto.")
    except anthropic.APIStatusError as e:
        log.error("%s: error %s del servicio", quien, getattr(e, "status_code", "?"))
        raise IANoDisponible("El servicio de IA no respondió bien. Intente de nuevo.")
    except anthropic.APIConnectionError:
        raise IANoDisponible("No hay conexión con el servicio de IA. Revise el internet e intente de nuevo.")

    if respuesta.stop_reason == "refusal":
        raise IANoDisponible("El servicio de IA no pudo atender esta solicitud. Hágalo a mano.")
    if respuesta.stop_reason == "max_tokens":
        raise IANoDisponible("La respuesta quedó incompleta por lo largo del contenido. Acórtelo e intente de nuevo.")
    texto = "".join(b.text for b in respuesta.content if getattr(b, "type", "") == "text").strip()
    datos = None
    if esquema:
        try:
            datos = json.loads(texto)
        except ValueError:
            raise IANoDisponible("La respuesta no llegó completa. Intente de nuevo.")
    uso = respuesta.usage
    entrada = (uso.input_tokens or 0) + (getattr(uso, "cache_read_input_tokens", 0) or 0) \
        + (getattr(uso, "cache_creation_input_tokens", 0) or 0)
    return Respuesta(texto=texto, modelo=getattr(respuesta, "model", "") or nombre_modelo, tokens_entrada=entrada,
                     tokens_salida=uso.output_tokens or 0, datos=datos)
