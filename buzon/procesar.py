"""Convierte un correo recibido en un aviso para el Coordinador TIC (o lo deja pasar).

Se deja pasar sin aviso: lo que viene de JANOTEC (personal, dominios propios y los mismos avisos de la plataforma),
los correos automáticos o masivos (boletines, respuestas automáticas, rebotes) y los remitentes que no son de un
cliente conocido. Lo demás se junta por conversación: las respuestas a un mismo asunto suman al mismo aviso, y
si el aviso ya estaba gestionado vuelve a «Por revisar» para que no se pierda el mensaje nuevo.
"""
import hashlib
import logging
import html
import re
from dataclasses import dataclass
from datetime import timedelta
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime

from django.db import transaction
from django.utils import timezone

from tickets.models import Ticket

from . import clientes
from .models import CorreoCliente, MensajeLeido

log = logging.getLogger(__name__)

MAX_CUERPO = 6000
DIAS_HILO = 60  # un mismo asunto de hace más de dos meses es otra conversación
_PREFIJO = re.compile(r"^\s*((re|rv|fw|fwd|reenviar|reenviado|res|aw|tr|r)\s*(\[\d+\])?\s*:\s*)+", re.I)
_RADICADO = re.compile(r"JNT-\d{4}-\d{6}")
_COTIZACION = re.compile(r"\bcotiza", re.I)
_TELEFONO = re.compile(r"(?<!\d)(3\d{2})[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")
# Dónde empieza lo citado de un correo anterior
_CITA = re.compile(
    r"^\s*(>|(El|On)\s.{5,200}(escribió|wrote)\s*:?\s*$|-{2,}\s*(Mensaje original|Original Message|Mensaje reenviado|"
    r"Forwarded message)|_{10,}\s*$|(De|From)\s*:\s*\S.*$)", re.I)
_BARRIDO = re.compile(r"barrido|reporte diario|informe diario", re.I)  # el reporte rutinario de la central, no una solicitud
_AUTOMATICOS = ("mailer-daemon", "postmaster", "no-reply", "noreply", "no_reply", "donotreply", "notificaciones@",
                "notifications@")


@dataclass
class Resultado:
    accion: str  # «nuevo», «agregado», «repetido», «ignorado» o «reporte» (de la central de monitoreo)
    motivo: str = ""
    correo: CorreoCliente | None = None
    reporte: object = None


_CUATRO_BYTES = re.compile("[\U00010000-\U0010FFFF]")


def sin_emojis(texto):
    """26/12/2026: la base de datos del servidor (MySQL utf8) no guarda caracteres de 4 bytes (emojis 👤📞✅):
    se quitan antes de guardar para que un correo con emojis no detenga la revisión del buzón."""
    return _CUATRO_BYTES.sub("", texto) if isinstance(texto, str) else texto


def huella(mensaje, crudo):
    base = (mensaje.get("message-id") or "").strip() or hashlib.sha256(crudo).hexdigest()
    return hashlib.sha256(base.encode("utf-8", "ignore")).hexdigest()


def hilo_de(asunto, remitente):
    """Asunto sin prefijos de respuesta ni reenvío, en minúsculas, más el dominio de quien escribe."""
    limpio = _PREFIJO.sub("", asunto or "")
    limpio = re.sub(r"\s+", " ", limpio).strip().lower() or "(sin asunto)"
    return f"{limpio[:240]}|{clientes.dominio(remitente)}"


def asunto_limpio(asunto):
    return re.sub(r"\s+", " ", _PREFIJO.sub("", asunto or "")).strip()


def _html_a_texto(contenido):
    contenido = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", contenido)
    contenido = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", contenido)
    contenido = re.sub(r"<[^>]+>", " ", contenido)
    return html.unescape(contenido)


def texto_del_mensaje(mensaje):
    """El texto del mensaje (sin lo citado de correos anteriores), en líneas limpias."""
    try:
        parte = mensaje.get_body(preferencelist=("plain", "html"))
    except Exception:  # noqa: BLE001 — un correo mal armado no detiene la revisión
        parte = None
    if parte is None:
        return ""
    try:
        contenido = parte.get_content()
    except Exception:  # noqa: BLE001
        contenido = (parte.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if parte.get_content_type() == "text/html":
        contenido = _html_a_texto(contenido)
    lineas = []
    for linea in contenido.replace("\r\n", "\n").replace("\xa0", " ").split("\n"):
        if _CITA.match(linea) and any(l.strip() for l in lineas):
            break
        lineas.append(linea.rstrip())
    texto = re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()
    return texto[:MAX_CUERPO]


def _adjuntos(mensaje):
    nombres = []
    try:
        for parte in mensaje.iter_attachments():
            nombre = parte.get_filename()
            if nombre and not (parte.get_content_maintype() == "image" and parte.get("content-id")):
                nombres.append(nombre[:150])
    except Exception:  # noqa: BLE001
        pass
    return nombres[:20]


def es_automatico(mensaje, remitente):
    auto = (mensaje.get("auto-submitted") or "").strip().lower()
    if auto and auto != "no":
        return True
    if (mensaje.get("precedence") or "").strip().lower() in ("bulk", "list", "junk", "auto_reply"):
        return True
    if mensaje.get("list-id") or mensaje.get("list-unsubscribe") or mensaje.get("x-autoreply"):
        return True
    return any(marca in remitente for marca in _AUTOMATICOS)


def _fecha(mensaje):
    try:
        fecha = parsedate_to_datetime(mensaje.get("date"))
        if timezone.is_naive(fecha):
            fecha = timezone.make_aware(fecha)
        return min(fecha, timezone.now())
    except Exception:  # noqa: BLE001
        return timezone.now()


def _ticket_mencionado(asunto, texto):
    for radicado in _RADICADO.findall(f"{asunto}\n{texto}"):
        ticket = Ticket.objects.filter(radicado=radicado).first()
        if ticket:
            return ticket
    return None


def telefono_en(texto):
    m = _TELEFONO.search(texto or "")
    return f"{m[1]} {m[2]} {m[3]}" if m else ""


def es_de_la_central(remitente):
    """La central de monitoreo escribe desde un correo de JANOTEC o de los que se pongan en BUZON_CENTRAL_REMITENTES."""
    import os
    otros = {c.strip().lower() for c in os.environ.get("BUZON_CENTRAL_REMITENTES", "").split(",") if c.strip()}
    return remitente in otros or clientes.es_interno(remitente)


def _reporte_de_central(mensaje, remitente):
    """Si el correo trae el Excel del reporte de la central, lo importa y devuelve el reporte; si no, None."""
    if not es_de_la_central(remitente):
        return None
    from . import monitoreo
    from .models import ReporteMonitoreo
    for nombre, contenido in monitoreo.adjuntos_de_reporte(mensaje):
        try:
            return monitoreo.importar(contenido, nombre, ReporteMonitoreo.Origen.CORREO, remitente=remitente,
                                      fecha_defecto=timezone.localtime(_fecha(mensaje)).date())
        except ValueError:
            continue  # otro Excel que no es el reporte
    return None


def procesar_enviado(crudo, carpeta="Enviados"):
    """Un correo de la carpeta de enviados del buzón: solo interesan las propuestas que se le mandaron a un cliente."""
    from . import propuestas

    mensaje = message_from_bytes(crudo, policy=policy.default)
    marca = huella(mensaje, crudo)
    if MensajeLeido.objects.filter(huella=marca).exists():
        return Resultado("repetido")
    _, remitente = parseaddr(str(mensaje.get("from") or ""))
    asunto = str(mensaje.get("subject") or "").strip()[:300]
    try:
        creadas = propuestas.registrar(mensaje, marca, carpeta, remitente.strip().lower(), sin_emojis(asunto),
                                       texto_del_mensaje(mensaje), _fecha(mensaje))
    except Exception:  # noqa: BLE001 — un correo raro no detiene la revisión: se anota y se sigue
        log.exception("Buzón: no se pudo revisar la propuesta del correo enviado «%s»", asunto)
        MensajeLeido.objects.create(huella=marca, motivo="error al leer la propuesta")
        return Resultado("ignorado", "error al leer la propuesta")
    MensajeLeido.objects.create(huella=marca, motivo="propuesta enviada" if creadas else "enviado sin propuesta")
    return Resultado("propuesta" if creadas else "ignorado", "propuesta enviada" if creadas else "enviado sin propuesta")


def procesar(crudo):
    """Revisa un correo (bytes tal como llega del buzón) y crea o actualiza su aviso. Nunca lo procesa dos veces."""
    mensaje = message_from_bytes(crudo, policy=policy.default)
    marca = huella(mensaje, crudo)
    if MensajeLeido.objects.filter(huella=marca).exists():
        return Resultado("repetido")
    nombre, remitente = parseaddr(str(mensaje.get("from") or ""))
    remitente = remitente.strip().lower()

    def ignorar(motivo):
        MensajeLeido.objects.create(huella=marca, motivo=motivo)
        return Resultado("ignorado", motivo)

    if not remitente or "@" not in remitente:
        return ignorar("sin remitente")
    if es_automatico(mensaje, remitente):
        return ignorar("automático o masivo")
    reporte = _reporte_de_central(mensaje, remitente)
    if reporte:  # 18/12/2026: el reporte diario de la central de monitoreo (Excel adjunto)
        MensajeLeido.objects.create(huella=marca, motivo="reporte de monitoreo")
        return Resultado("reporte", "reporte de monitoreo", reporte=reporte)
    asunto = str(mensaje.get("subject") or "").strip()[:300]
    texto = texto_del_mensaje(mensaje)
    nota = ""
    if remitente in clientes.central_de_monitoreo() and not _BARRIDO.search(asunto):
        # 23/12/2026: la central pide una visita por la falla de un cliente: se avisa con la sede que nombra
        sedes = clientes.sedes_en_texto(f"{asunto}\n{texto}")
        empresas = list(dict.fromkeys(s.empresa for s in sedes))
        nota = ("Lo envía la central de monitoreo" + (f" · sede probable: {sedes[0].nombre} ({sedes[0].empresa})"
                                                       if sedes else " · no se reconoció la sede: elíjala al radicar"))[:300]
    elif clientes.es_interno(remitente):
        # 26/12/2026: JANOTEC le mandó una propuesta a un cliente con copia al coordinador: se registra para el ticket
        from . import propuestas

        try:
            hay = propuestas.registrar(mensaje, marca, "INBOX", remitente, asunto, texto, _fecha(mensaje))
        except Exception:  # noqa: BLE001
            log.exception("Buzón: no se pudo revisar la propuesta del correo «%s»", asunto)
            hay = []
        if hay:
            MensajeLeido.objects.create(huella=marca, motivo="propuesta enviada")
            return Resultado("propuesta", "propuesta enviada")
        return ignorar("de JANOTEC")
    else:
        empresas = clientes.empresas_del_remitente(remitente)
        if not empresas:
            return ignorar("remitente sin cliente")

    ticket = _ticket_mencionado(asunto, texto)
    clase = (CorreoCliente.Clase.RESPUESTA if ticket else
             CorreoCliente.Clase.COTIZACION if _COTIZACION.search(f"{asunto} {texto[:500]}") else
             CorreoCliente.Clase.SERVICIO)
    recibido = _fecha(mensaje)
    hilo = hilo_de(asunto, remitente)
    datos = {"remitente": remitente, "remitente_nombre": sin_emojis((nombre or "").strip())[:200], "asunto": sin_emojis(asunto),
             "cuerpo": sin_emojis(texto), "adjuntos": [sin_emojis(a) for a in _adjuntos(mensaje)], "telefono": telefono_en(texto)}
    if nota:
        datos["nota"] = sin_emojis(nota)
    with transaction.atomic():
        correo = (CorreoCliente.objects.select_for_update()
                  .filter(hilo=hilo, recibido__gte=recibido - timedelta(days=DIAS_HILO)).order_by("-recibido").first())
        if correo:
            accion = "agregado"
            correo.mensajes += 1
            if recibido >= correo.recibido:  # el aviso muestra el último mensaje de la conversación
                for campo, valor in datos.items():
                    if valor or campo in ("cuerpo", "adjuntos"):
                        setattr(correo, campo, valor)
                correo.recibido = recibido
            correo.primer_recibido = min(correo.primer_recibido, recibido)
            if ticket and not correo.ticket_id:
                correo.ticket = ticket
            if correo.ticket_id:
                correo.clase = CorreoCliente.Clase.RESPUESTA
            correo.estado = CorreoCliente.Estado.NUEVO  # un mensaje nuevo siempre se vuelve a revisar
            correo.save()
        else:
            accion = "nuevo"
            correo = CorreoCliente.objects.create(
                hilo=hilo, clase=clase, ticket=ticket, recibido=recibido, primer_recibido=recibido,
                empresa=empresas[0] if len(empresas) == 1 else (ticket.empresa if ticket else None), **datos)
            correo.empresas.set(empresas)
        MensajeLeido.objects.create(huella=marca, correo=correo, motivo=accion)
    return Resultado(accion, correo=correo)

