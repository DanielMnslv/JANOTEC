"""Modo de pruebas del correo: lo que iba para un cliente llega a un buzón de pruebas.

Con CORREO_CLIENTES_PRUEBA en el .env, todo destinatario que no sea del personal JANOTEC (ni un buzón
NOTIFICAR_*) se reemplaza por ese correo, y el asunto dice a quién iba. El personal recibe normal.

Los correos del cliente PRUEBA no le llegan a nadie más que a quienes prueban: lo de comercial y bodega a
CORREO_COMERCIAL_PRUEBA, y lo demás (coordinación, técnicos, dirección, cliente) a CORREO_CLIENTES_PRUEBA.
"""
import logging
import re
from contextvars import ContextVar
from email.utils import parseaddr

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.backends import smtp as smtp_backend
from django.db.models import Q

log = logging.getLogger(__name__)


def correos_internos():
    from accounts.models import Usuario

    internos = {e.lower() for e in Usuario.objects.exclude(email="").exclude(rol=Usuario.Rol.CLIENTE, is_superuser=False)
                .values_list("email", flat=True)}
    for nombre in dir(settings):
        if nombre.startswith("NOTIFICAR_") and isinstance(getattr(settings, nombre), str):
            internos |= {c.strip().lower() for c in getattr(settings, nombre).replace(",", ";").split(";") if c.strip()}
    return internos


RADICADO = re.compile(r"JNT-\d{4}-\d{6}")
MARCA_PRUEBA = re.compile(r"\bPRUEBA\b")


def es_de_prueba(mensaje):
    """Si nombra radicados, todos deben ser del cliente PRUEBA; si no nombra ninguno, lo dice el asunto."""
    from tickets.models import Ticket

    textos = [mensaje.subject, mensaje.body] + [a[0] for a in getattr(mensaje, "alternatives", []) if isinstance(a[0], str)]
    radicados = set(RADICADO.findall(" ".join(textos)))
    if not radicados:
        return bool(MARCA_PRUEBA.search(mensaje.subject))
    empresas = list(Ticket.objects.filter(radicado__in=radicados).values_list("empresa__razon_social", flat=True))
    return len(empresas) == len(radicados) and all(MARCA_PRUEBA.match(e or "") for e in empresas)


def correos_comercial_y_bodega():
    from accounts.models import Usuario

    correos = {e.lower() for e in Usuario.objects.exclude(email="").filter(
        Q(rol__in=[Usuario.Rol.BODEGA, Usuario.Rol.COMERCIAL, Usuario.Rol.ADMINISTRATIVO]) | Q(tambien_comercial=True)
        | Q(tambien_administrativo=True)).values_list("email", flat=True)}
    for buzon in (settings.NOTIFICAR_COMERCIAL_EMAIL, settings.NOTIFICAR_ADMINISTRATIVA_EMAIL):
        correos |= {c.strip().lower() for c in buzon.replace(",", ";").split(";") if c.strip()}
    return correos


_BODY = re.compile(r"<body[^>]*>", re.I)
try:  # Django 5.2 guarda las alternativas como EmailAlternative(content, mimetype)
    from django.core.mail.message import EmailAlternative as _Alternativa
except ImportError:  # pragma: no cover — versiones anteriores usan tuplas
    def _Alternativa(contenido, tipo):
        return (contenido, tipo)


def marcar_prueba(mensaje, iba_para, de=""):
    """Deja claro que es un correo de prueba sin ensuciar el asunto.

    El asunto solo lleva «[PRUEBA]». De quién era y a quién le habría llegado va en una franja amarilla
    arriba del correo (y en las primeras líneas del texto plano).
    """
    from django.utils.html import escape

    if not mensaje.subject.startswith("[PRUEBA]"):
        mensaje.subject = f"[PRUEBA] {mensaje.subject}"
    detalle = (f"De: {de} · " if de else "") + f"Iba para: {', '.join(iba_para)}"
    mensaje.body = f"*** CORREO DE PRUEBA · {detalle} ***\n\n{mensaje.body}"
    franja = ('<div style="background:#fff3cd;border-bottom:2px solid #e0b400;padding:10px 16px;font-family:Arial,'
              'Helvetica,sans-serif;font-size:13px;line-height:1.5;color:#5c4400;text-align:center;">'
              '<b>Correo de prueba</b> · solo le llegó a quien está probando la plataforma.<br>'
              f'{escape(detalle)}</div>')
    alternativas = []
    for contenido, tipo in getattr(mensaje, "alternatives", []) or []:
        if tipo == "text/html" and isinstance(contenido, str):
            marca = _BODY.search(contenido)
            contenido = contenido[:marca.end()] + franja + contenido[marca.end():] if marca else franja + contenido
        alternativas.append(_Alternativa(contenido, tipo))
    if hasattr(mensaje, "alternatives"):
        mensaje.alternatives = alternativas


def a_quienes_prueban(mensaje):
    """Cambia los destinatarios por quienes prueban; la franja de prueba conserva a quién iba."""
    prueba = settings.CORREO_CLIENTES_PRUEBA
    comercial = settings.CORREO_COMERCIAL_PRUEBA or prueba
    de_comercial = correos_comercial_y_bodega()
    originales = list(dict.fromkeys(list(mensaje.to or []) + list(mensaje.cc or []) + list(mensaje.bcc or [])))
    destinos = {comercial if d.split("<")[-1].strip(" >").lower() in de_comercial else prueba for d in originales}
    mensaje.to, mensaje.cc, mensaje.bcc = sorted(destinos), [], []
    marcar_prueba(mensaje, originales)


class RedirigirClientesBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently)
        self.real = get_connection(settings.EMAIL_BACKEND_REAL, fail_silently=fail_silently, **kwargs)

    def open(self):
        return self.real.open()

    def close(self):
        return self.real.close()

    def send_messages(self, mensajes):
        prueba = settings.CORREO_CLIENTES_PRUEBA
        internos = correos_internos() | {prueba.lower()}
        for m in mensajes:
            if es_de_prueba(m):
                a_quienes_prueban(m)
                continue
            externos = []
            for campo in ("to", "cc", "bcc"):
                lista = getattr(m, campo) or []
                fuera = [d for d in lista if d.split("<")[-1].strip(" >").lower() not in internos]
                externos += fuera
                setattr(m, campo, [d for d in lista if d not in fuera])
            if externos:
                m.to = list(m.to) + [prueba]
                marcar_prueba(m, externos)
        return self.real.send_messages(mensajes)


def todo_a_pruebas(mensajes):
    """Cambia TODOS los destinatarios (clientes, personal y proveedores) por el buzón o buzones de pruebas.

    El asunto dice de quién era y para quién iba, para revisar a quién le habría llegado de verdad.
    Devuelve solo los mensajes que se pueden enviar: sin buzón de pruebas no sale ninguno.
    """
    pruebas = [c.strip() for c in settings.CORREO_CLIENTES_PRUEBA.replace(";", ",").split(",") if c.strip()]
    if not pruebas:
        log.warning("CORREO_MODO=todo sin CORREO_CLIENTES_PRUEBA: no se envió ningún correo.")
        return []
    for m in mensajes:
        originales = list(dict.fromkeys(list(m.to or []) + list(m.cc or []) + list(m.bcc or [])))
        de = parseaddr(m.from_email or settings.DEFAULT_FROM_EMAIL)[0]
        m.to, m.cc, m.bcc = pruebas, [], []
        marcar_prueba(m, originales, de)
    return list(mensajes)


class TodoAPruebasBackend(RedirigirClientesBackend):
    """Para simulaciones: TODO correo (también los del personal) llega solo al buzón de pruebas."""

    def send_messages(self, mensajes):
        return self.real.send_messages(todo_a_pruebas(mensajes))


# --- Quién envía: el correo sale con el nombre de quien hizo la acción --------------------------------
# Todos los correos salen por un solo buzón autenticado en el SMTP de Plesk (DEFAULT_FROM_EMAIL). Lo que
# cambia es el nombre visible («Daniel Felipe Jiménez · JANOTEC») y el «Responder a», que apunta al correo
# corporativo de esa persona: así quien recibe ve quién se lo mandó y le responde directo a ella.

_actor = ContextVar("correo_actor", default=None)


class RemitenteMiddleware:
    """Recuerda, mientras dura la petición, qué usuario interno está actuando (para firmar sus correos)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        usuario = getattr(request, "user", None)
        marca = _actor.set(usuario if usuario is not None and usuario.is_authenticated else None)
        try:
            return self.get_response(request)
        finally:
            _actor.reset(marca)


def _es_interno(usuario):
    """Personal JANOTEC con correo: los clientes no firman correos de la plataforma."""
    from accounts.models import Usuario

    return bool(usuario and usuario.email and (usuario.is_superuser or usuario.rol != Usuario.Rol.CLIENTE))


def firmar(mensaje, usuario=None):
    """Pone el nombre de quien actúa como remitente visible y decide a dónde llegan las respuestas.

    La dirección del remitente sigue siendo el buzón de envío (Plesk solo deja enviar desde el buzón que
    inicia sesión), que es el oficial de atención al cliente. Entre el personal, «Responder a» es el correo
    de quien actúa; si el correo va a un cliente o a alguien de fuera, la respuesta llega al buzón oficial.
    Si el mensaje ya trae otro remitente o un «Responder a», se respeta.
    """
    usuario = usuario or _actor.get()
    if not _es_interno(usuario):
        return mensaje
    buzon = parseaddr(settings.DEFAULT_FROM_EMAIL)[1]
    if mensaje.from_email not in (None, "", settings.DEFAULT_FROM_EMAIL) and parseaddr(mensaje.from_email)[1] != buzon:
        return mensaje
    nombre = usuario.get_full_name() or usuario.username
    # Sin formataddr: Django codifica el encabezado al enviar (formataddr lo dejaría ilegible en el asunto).
    mensaje.from_email = f'"{nombre.replace(chr(34), "")} · JANOTEC" <{buzon}>'
    if not mensaje.reply_to:
        internos = correos_internos()
        destinos = list(mensaje.to or []) + list(mensaje.cc or []) + list(mensaje.bcc or [])
        solo_personal = all(parseaddr(d)[1].lower() in internos for d in destinos)
        mensaje.reply_to = [usuario.email] if solo_personal else [buzon]
    return mensaje


def con_diseno(mensaje):
    """Todo correo sale con el diseño de JANOTEC: si solo trae texto plano, se le agrega la versión HTML.

    La versión HTML se arma del texto (tickets.notificaciones.html_desde_texto): encabezado con la marca,
    datos «Etiqueta: valor» en tabla, el primer enlace como botón y la firma de quien lo envía.
    """
    from django.core.mail import EmailMultiAlternatives

    from tickets.notificaciones import html_desde_texto

    if getattr(mensaje, "content_subtype", "plain") != "plain":
        return mensaje
    if any(tipo == "text/html" for _, tipo in getattr(mensaje, "alternatives", []) or []):
        return mensaje
    try:
        html = html_desde_texto(mensaje.subject, mensaje.body or "")
    except Exception:  # noqa: BLE001 — si el diseño falla, el correo sale igual en texto
        log.exception("No se pudo armar la versión HTML de «%s»", mensaje.subject)
        return mensaje
    if not isinstance(mensaje, EmailMultiAlternatives):
        mensaje.__class__ = EmailMultiAlternatives
        mensaje.alternatives = []
    mensaje.attach_alternative(html, "text/html")
    return mensaje


def con_copia_oculta(mensaje):
    """CORREO_COPIA_OCULTA (09/12/2026): quien administra la plataforma recibe copia oculta de todo lo que sale,
    salvo si ya es destinatario. Los demás destinatarios no lo ven."""
    copias = [c.strip() for c in settings.CORREO_COPIA_OCULTA.replace(";", ",").split(",") if c.strip()]
    if not copias:
        return mensaje
    ya = {parseaddr(d)[1].lower() for d in list(mensaje.to or []) + list(mensaje.cc or []) + list(mensaje.bcc or [])}
    mensaje.bcc = list(mensaje.bcc or []) + [c for c in copias if c.lower() not in ya]
    return mensaje


class JanotecBackend(RedirigirClientesBackend):
    """El que usa la plataforma: firma cada correo con quien actúa y aplica el modo del .env (CORREO_MODO).

    - real: sale a quien corresponde.
    - clientes: lo que iba para un cliente llega al buzón de pruebas; el personal recibe normal.
    - todo: nada sale a nadie más que al buzón de pruebas (para configurar sin que los clientes
      ni el personal reciban correos de verdad).
    """

    def send_messages(self, mensajes):
        mensajes = [con_diseno(firmar(m)) for m in mensajes]
        modo = settings.CORREO_MODO
        if modo == "todo":
            return self.real.send_messages(todo_a_pruebas(mensajes))
        mensajes = [con_copia_oculta(m) for m in mensajes]
        if modo == "clientes" and settings.CORREO_CLIENTES_PRUEBA:
            return super().send_messages(mensajes)
        return self.real.send_messages(mensajes)


# --- Conexión al correo de Plesk desde el mismo servidor --------------------------------------------
# La plataforma y el correo viven en el mismo servidor. Desde adentro, «janotec.app» puede apuntar a otra
# máquina, así que se conecta a 127.0.0.1, pero el certificado se valida con el nombre para el que está
# hecho (EMAIL_CERTIFICADO_NOMBRE=janotec.app). La conexión sigue cifrada y verificada.

def _con_nombre(base, nombre):
    """Clase de conexión SMTP que valida el certificado con «nombre» en vez de con la dirección usada."""

    class Conexion(base):
        def _get_socket(self, host, port, timeout):
            self._host = nombre  # SMTP_SSL envuelve el socket validando contra self._host
            return super()._get_socket(host, port, timeout)

        def starttls(self, *args, **kwargs):
            self._host = nombre  # STARTTLS (puerto 587) también valida contra self._host
            return super().starttls(*args, **kwargs)

    return Conexion


class SMTPServidorLocalBackend(smtp_backend.EmailBackend):
    """SMTP normal; si hay EMAIL_CERTIFICADO_NOMBRE, valida el certificado con ese nombre."""

    @property
    def connection_class(self):
        base = super().connection_class
        nombre = getattr(settings, "EMAIL_CERTIFICADO_NOMBRE", "")
        return _con_nombre(base, nombre) if nombre else base
