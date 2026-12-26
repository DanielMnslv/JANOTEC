"""Lectura del buzón por IMAP, solo lectura.

La carpeta se abre en modo de solo lectura y los mensajes se piden con BODY.PEEK: no se marcan como leídos, no se
mueven y no se borran. El buzón sigue igual para quien lo abra en el webmail.

Variables del .env del servidor (la clave nunca va en el código):
    BUZON_IMAP_HOST        servidor IMAP (p. ej. el del webmail; en el mismo Plesk puede ser 127.0.0.1)
    BUZON_IMAP_PUERTO      993 por defecto (SSL); 143 con BUZON_IMAP_SSL=0 usa STARTTLS
    BUZON_IMAP_SSL         1 por defecto. Con 0 y el host 127.0.0.1 (el correo en el mismo servidor que la
                           plataforma), la conexión va por dentro del servidor, sin salir a la red: no usa
                           certificado, así que un certificado vencido o con otro nombre no la detiene.
    BUZON_IMAP_USUARIO     el correo completo del buzón del Coordinador TIC
    BUZON_IMAP_CLAVE       su contraseña
    BUZON_IMAP_CARPETA     INBOX por defecto
    BUZON_IMAP_CERTIFICADO_NOMBRE  si el certificado del servidor tiene otro nombre (p. ej. al usar 127.0.0.1)
"""
import imaplib
import os
import re
import socket
import ssl
from datetime import timedelta

from django.utils import timezone

MAX_POR_REVISION = 200
_MESES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class SinConfigurar(Exception):
    """Faltan variables del buzón en el .env."""


def configuracion():
    datos = {
        "host": os.environ.get("BUZON_IMAP_HOST", "").strip(),
        "puerto": int(os.environ.get("BUZON_IMAP_PUERTO", "") or (993 if _ssl() else 143)),
        "usuario": os.environ.get("BUZON_IMAP_USUARIO", "").strip(),
        # Sin saltos de línea sobrantes: un .env guardado desde Windows deja un «\r» al final que rompe el LOGIN
        "clave": os.environ.get("BUZON_IMAP_CLAVE", "").strip("\r\n"),
        "carpeta": os.environ.get("BUZON_IMAP_CARPETA", "").strip() or "INBOX",
        "certificado": os.environ.get("BUZON_IMAP_CERTIFICADO_NOMBRE", "").strip(),
    }
    faltan = [v for v, k in (("BUZON_IMAP_HOST", "host"), ("BUZON_IMAP_USUARIO", "usuario"),
                             ("BUZON_IMAP_CLAVE", "clave")) if not datos[k]]
    if faltan:
        raise SinConfigurar("Faltan en el .env: " + ", ".join(faltan))
    return datos


def configurado():
    try:
        configuracion()
        return True
    except SinConfigurar:
        return False


def _ssl():
    return os.environ.get("BUZON_IMAP_SSL", "1").strip().lower() not in ("0", "no", "false")


class _IMAPConNombre(imaplib.IMAP4_SSL):
    """IMAP con SSL que valida el certificado contra ``nombre`` en vez del host (p. ej. 127.0.0.1)."""

    def __init__(self, host, port, nombre, contexto, timeout):
        self._nombre = nombre
        super().__init__(host, port, ssl_context=contexto, timeout=timeout)

    def _create_socket(self, timeout):
        sock = socket.create_connection((self.host, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self._nombre)


LOCALES = {"127.0.0.1", "::1", "localhost"}


def es_local(host):
    """El correo está en el mismo servidor: la conexión no sale de la máquina."""
    return host.strip().lower() in LOCALES


def conectar():
    c = configuracion()
    contexto = ssl.create_default_context()  # siempre valida el certificado
    if _ssl():
        if c["certificado"]:
            conexion = _IMAPConNombre(c["host"], c["puerto"], c["certificado"], contexto, 30)
        else:
            conexion = imaplib.IMAP4_SSL(c["host"], c["puerto"], ssl_context=contexto, timeout=30)
    elif es_local(c["host"]):
        # 21/12/2026: dentro del mismo servidor no hace falta cifrar (nada sale a la red), así que no depende
        # del certificado del correo. Solo para 127.0.0.1: a cualquier otro host se exige STARTTLS.
        conexion = imaplib.IMAP4(c["host"], c["puerto"], timeout=30)
    else:
        conexion = imaplib.IMAP4(c["host"], c["puerto"], timeout=30)
        conexion.starttls(ssl_context=contexto)
    entrar(conexion, c["usuario"], c["clave"])
    return conexion, c["carpeta"]


class DatosInvalidos(imaplib.IMAP4.error):
    """El usuario del .env no parece un correo (espacios, comillas o sin @)."""


def entrar(conexion, usuario, clave):
    """Inicia sesión. 21/12/2026: con AUTHENTICATE PLAIN si el servidor lo ofrece, porque así la clave viaja tal cual
    (con tildes, comillas, espacios o símbolos) y no rompe el comando como puede pasar con LOGIN."""
    if " " in usuario or '"' in usuario or "@" not in usuario:
        raise DatosInvalidos("BUZON_IMAP_USUARIO debe ser solo el correo completo del buzón, sin espacios ni "
                             "comillas (p. ej. nombre@dominio.com).")
    capacidades = [str(x).upper() for x in getattr(conexion, "capabilities", ()) or ()]
    if "AUTH=PLAIN" in capacidades:
        plano = b"\0" + usuario.encode("utf-8") + b"\0" + clave.encode("utf-8")
        conexion.authenticate("PLAIN", lambda _reto: plano)
    else:
        conexion.login(usuario, clave)


def _uidvalidity(conexion):
    _tipo, datos = conexion.response("UIDVALIDITY")
    try:
        return int(datos[0])
    except (TypeError, ValueError, IndexError):
        return None


def leer_nuevos(conexion, carpeta, uidvalidity, ultimo_uid, dias):
    """Los mensajes nuevos desde ``ultimo_uid`` (o de los últimos ``dias`` si es la primera vez o el buzón se
    renumeró). Devuelve (uidvalidity, [(uid, bytes)]), del más viejo al más nuevo y como máximo 200 por revisión."""
    tipo, _ = conexion.select(_entre_comillas(carpeta), readonly=True)
    if tipo != "OK":
        raise imaplib.IMAP4.error(f"No se pudo abrir la carpeta {carpeta}.")
    validez = _uidvalidity(conexion)
    if ultimo_uid and validez == uidvalidity:
        tipo, datos = conexion.uid("SEARCH", None, f"UID {ultimo_uid + 1}:*")
    else:
        desde = timezone.localdate() - timedelta(days=dias)
        tipo, datos = conexion.uid("SEARCH", None, f"SINCE {desde.day:02d}-{_MESES[desde.month - 1]}-{desde.year}")
    uids = sorted(int(u) for u in (datos[0] or b"").split() if int(u) > (ultimo_uid if validez == uidvalidity else 0))
    mensajes = []
    for uid in uids[:MAX_POR_REVISION]:
        tipo, partes = conexion.uid("FETCH", str(uid), "(BODY.PEEK[])")
        crudo = next((p[1] for p in partes or [] if isinstance(p, tuple) and len(p) > 1), None)
        if tipo == "OK" and crudo:
            mensajes.append((uid, crudo))
    return validez, mensajes


def _entre_comillas(carpeta):
    return carpeta if re.fullmatch(r"[A-Za-z0-9._/-]+", carpeta) else '"' + carpeta.replace('"', '\\"') + '"'


def carpeta_enviados(conexion):
    """La carpeta de enviados del buzón (26/12/2026), para encontrar las propuestas que se mandaron desde él.

    BUZON_IMAP_CARPETA_ENVIADOS en el .env la fija («0» la apaga). Si no está, se busca la marcada \\Sent por el
    servidor o una con nombre conocido (Sent, Enviados, INBOX.Sent…)."""
    elegida = os.environ.get("BUZON_IMAP_CARPETA_ENVIADOS", "").strip()
    if elegida:
        return None if elegida in ("0", "no") else elegida
    try:
        tipo, lineas = conexion.list()
    except Exception:  # noqa: BLE001
        return None
    nombres = []
    for crudo in lineas or []:
        linea = crudo.decode(errors="ignore") if isinstance(crudo, bytes) else str(crudo)
        m = re.match(r'\((?P<marcas>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<nombre>.+)$', linea)
        if not m:
            continue
        nombre = m.group("nombre").strip().strip('"')
        if "\\Sent" in m.group("marcas"):
            return nombre
        nombres.append(nombre)
    for conocido in ("INBOX.Sent", "Sent", "Enviados", "INBOX.Enviados", "Sent Items", "Elementos enviados", "INBOX.Sent Items"):
        for n in nombres:
            if n.lower() == conocido.lower():
                return n
    return None
