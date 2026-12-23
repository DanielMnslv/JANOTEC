"""¿De qué cliente es este correo?

Primero por el correo exacto (usuarios cliente, encargados, contacto de la empresa, quien aprueba el ingreso,
contactos de las sedes y correos de respuesta de los tickets); si no aparece, por el dominio (p. ej. otra persona
de @empresacliente.com), salvo los dominios públicos (gmail, hotmail…). Los correos del personal y de las empresas
del grupo no son de clientes.
"""
import os
import re

from django.conf import settings
from django.db.models import Q

from accounts.models import EncargadoCliente, Empresa, Sede, Usuario
from tickets.models import Ticket

DOMINIOS_PUBLICOS = {
    "gmail.com", "googlemail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es", "live.com", "live.com.co",
    "yahoo.com", "yahoo.es", "yahoo.com.co", "icloud.com", "me.com", "msn.com", "aol.com", "protonmail.com",
    "proton.me",
}
_SEPARADOR = re.compile(r"[;,\s]+")


def _lista(texto):
    return {c.strip().lower() for c in _SEPARADOR.split(texto or "") if "@" in c}


def dominio(correo):
    return correo.rsplit("@", 1)[-1].lower() if "@" in correo else ""


def dominios_propios():
    """Dominios de JANOTEC: lo que llega de ahí no es de un cliente (incluye los avisos de la misma plataforma)."""
    propios = {d.strip().lower().lstrip("@") for d in
               os.environ.get("BUZON_DOMINIOS_PROPIOS", "janotec.app,janotec.com.co,seguridadjano.com").split(",")
               if d.strip()}
    for correo in (settings.DEFAULT_FROM_EMAIL, os.environ.get("BUZON_IMAP_USUARIO", "")):
        if "@" in correo:
            propios.add(dominio(correo.strip("<> \"")))
    return propios


def es_interno(correo):
    """Del personal JANOTEC o de un dominio propio."""
    correo = correo.lower()
    if dominio(correo) in dominios_propios():
        return True
    return Usuario.objects.filter(email__iexact=correo).exclude(rol=Usuario.Rol.CLIENTE).exists()


def central_de_monitoreo():
    """Los correos de la central de monitoreo de Seguridad Jano: escriben desde un dominio propio, pero lo que piden
    (una visita por una falla de un cliente) es trabajo que hay que radicar (23/12/2026)."""
    texto = os.environ.get("BUZON_CENTRAL_SOLICITUDES", "lidercentral@seguridadjano.com")
    return {c.strip().lower() for c in texto.split(",") if "@" in c}


def sedes_en_texto(texto, maximo=3):
    """Las sedes cliente que el texto nombra («…alarma de Llanogas Chipaque»): cuenta cuántas palabras propias de la sede
    y de su empresa aparecen. Devuelve las mejores (la primera es la más probable)."""
    from buzon.monitoreo import VACIAS, normalizar

    palabras = set(normalizar(texto).split())
    puntajes = []
    for s in Sede.objects.filter(activa=True, empresa__activa=True, empresa__es_del_grupo=False).select_related("empresa"):
        de_sede = {p for p in set(normalizar(s.nombre).split()) - VACIAS - {"principal", "oficina", "punto", "eds"} if len(p) > 3}
        de_empresa = {p for p in set(normalizar(s.empresa.razon_social).split()) - VACIAS
                      - {"empresa", "servicios", "publicos", "bic", "esp", "colombia", "sociedad"} if len(p) > 3}
        if not de_sede or not de_sede <= palabras:
            continue
        puntajes.append((len(de_sede) * 2 + len(de_empresa & palabras), s))
    puntajes.sort(key=lambda x: -x[0])
    return [s for _, s in puntajes[:maximo]]


def _coincide(texto, correo, por_dominio):
    correos = _lista(texto)
    if por_dominio:
        return any(dominio(c) == correo for c in correos)
    return correo in correos


def empresas_del_remitente(correo):
    """Las empresas cliente (activas, fuera del grupo) que corresponden al remitente, de la más probable a la menos."""
    correo = correo.strip().lower()
    if not correo or "@" not in correo:
        return []
    empresas = _buscar(correo, por_dominio=False)
    if not empresas and dominio(correo) not in DOMINIOS_PUBLICOS:
        empresas = _buscar(dominio(correo), por_dominio=True)
    return empresas


def _buscar(valor, por_dominio):
    """``valor`` es el correo completo o, si ``por_dominio``, solo el dominio."""
    patron = f"@{valor}" if por_dominio else valor
    encontradas = {}

    def sumar(empresa_id, peso):
        if empresa_id:
            encontradas[empresa_id] = encontradas.get(empresa_id, 0) + peso

    for u in Usuario.objects.filter(rol=Usuario.Rol.CLIENTE, email__icontains=patron).exclude(empresa=None):
        if _coincide(u.email, valor, por_dominio):
            sumar(u.empresa_id, 5)
    for e in EncargadoCliente.objects.filter(correo__icontains=patron, activo=True):
        if _coincide(e.correo, valor, por_dominio):
            sumar(e.empresa_id, 4)
    for e in Empresa.objects.filter(Q(email_contacto__icontains=patron) | Q(aprueban_ingreso__icontains=patron)):
        if _coincide(f"{e.email_contacto};{e.aprueban_ingreso}", valor, por_dominio):
            sumar(e.pk, 3)
    for s in Sede.objects.filter(contacto_email__icontains=patron, activa=True):
        if _coincide(s.contacto_email, valor, por_dominio):
            sumar(s.empresa_id, 2)
    for empresa_id, contactos in (Ticket.objects.filter(contacto_email__icontains=patron).exclude(empresa=None)
                                  .order_by("-creado").values_list("empresa_id", "contacto_email")[:300]):
        if _coincide(contactos, valor, por_dominio):
            sumar(empresa_id, 1)
    if not encontradas:
        return []
    validas = Empresa.objects.filter(pk__in=encontradas, activa=True, es_del_grupo=False)
    return sorted(validas, key=lambda e: (-encontradas[e.pk], e.razon_social))
