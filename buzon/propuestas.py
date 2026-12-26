"""Propuestas enviadas por correo (26/12/2026).

Detecta en el buzón las propuestas que JANOTEC le manda a sus clientes por correo (en «Enviados» del buzón o con
copia al coordinador), lee el PDF (código PE-…, cliente, NIT, sede, objeto y valor sin IVA), propone el ticket y,
cuando el coordinador confirma, la deja como versión de la propuesta del ticket con su PDF. No le envía nada al
cliente: él ya la recibió por correo.

Cómo se elige el ticket, en orden:
1. el radicado JNT-… que nombre el correo o el PDF;
2. si el código ya existe, es la misma propuesta (queda asignada sola); si es otra versión del mismo proyecto
   (PE-AAAA-MM-NNN), el ticket de las versiones anteriores;
3. el cliente (por NIT, por el correo del destinatario o por la razón social) y, entre sus tickets con trámite
   comercial abierto, primero los que esperan propuesta y luego el que más se parezca al objeto.
"""
import hashlib
import io
import logging
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from email.utils import getaddresses

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

log = logging.getLogger(__name__)

NOMBRE_PROPUESTA = re.compile(r"propuesta|cotizaci|oferta|\bPE[-_ ]?\d{4}", re.I)
TEXTO_PROPUESTA = re.compile(r"propuesta econ[oó]mica|n[°º.o]*\s*propuesta|cotizaci[oó]n\s*n|oferta comercial", re.I)
CODIGO = re.compile(r"\bPE-\d{4}-\d{2}-\d{2,3}(?:-V\d+)?\b", re.I)
RADICADO = re.compile(r"\bJNT-\d{4}-\d{6}\b", re.I)
RELLENO = {"sa", "sas", "s", "a", "esp", "de", "del", "la", "las", "los", "el", "y", "ltda", "cia", "e"}
# Lo que no es una propuesta nuestra aunque hable de cotizar: informes, solicitudes de cotización (RFP) y
# documentos de requerimientos (26/12/2026, primera corrida en producción)
NO_ES_PROPUESTA = re.compile(r"informe|solicitud[\s_-]*(?:de[\s_-]*)?cotizaci|\brfp\b|requerimiento|borrador", re.I)


def _empresas_clientes():
    from accounts.models import Empresa
    return Empresa.objects.filter(activa=True, es_del_grupo=False)


def _llano(t):
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()


def _palabras(t):
    return {p for p in re.findall(r"[a-z0-9]+", _llano(t)) if p not in RELLENO and len(p) > 2}


def _valor(texto):
    """«$ 12.345.678» / «12,345,678.00» → Decimal(12345678)."""
    t = re.sub(r"[^\d.,]", "", texto or "")
    if not t:
        return None
    if re.search(r"[.,]\d{2}$", t) and len(t) > 3:  # decimales al final
        t = t[:-3]
    t = re.sub(r"[.,]", "", t)
    try:
        v = Decimal(t)
    except InvalidOperation:
        return None
    return v if v >= 1000 else None


def leer_pdf(contenido):
    """{'codigo', 'valor', 'cliente', 'nit', 'sede', 'objeto', 'radicados', 'texto'} leído del PDF de la propuesta."""
    from pypdf import PdfReader

    try:
        lector = PdfReader(io.BytesIO(contenido))
        texto = "\n".join((p.extract_text() or "") for p in lector.pages[:6])
    except Exception:  # noqa: BLE001 — PDF dañado o protegido: igual se registra, sin datos
        texto = ""
    lineas = [" ".join(x.split()) for x in texto.splitlines() if x.strip()]

    def campo(*etiquetas):
        for i, linea in enumerate(lineas):
            for etiqueta in etiquetas:
                m = re.match(rf"{etiqueta}\s*:?\s*(.*)$", linea, re.I)
                if m:
                    valor = m.group(1).strip() or (lineas[i + 1] if i + 1 < len(lineas) else "")
                    return valor.strip()
        return ""

    codigo = (CODIGO.search(texto) or CODIGO.search(campo(r"N[°º.o]*\s*Propuesta")) or None)
    valor = None
    for etiqueta in (r"TOTAL\s*\(sin IVA\)", r"Valor antes de IVA", r"Subtotal sin IVA", r"SUBTOTAL", r"VALOR TOTAL"):
        m = re.search(etiqueta + r"\s*:?\s*\$?\s*([\d.,]{4,})", texto, re.I)
        if m and _valor(m.group(1)):
            valor = _valor(m.group(1))
            break
    return {
        "codigo": codigo.group(0).upper() if codigo else "",
        "valor": valor,
        "cliente": campo(r"Cliente", r"Señores")[:200],
        "nit": re.sub(r"[^\d-]", "", campo(r"NIT"))[:30],
        "sede": campo(r"Sede")[:200],
        "objeto": campo(r"Objeto")[:300],
        "radicados": sorted({r.upper() for r in RADICADO.findall(texto)}),
        "es_propuesta": bool(TEXTO_PROPUESTA.search(texto) or CODIGO.search(texto)),
    }


def pdfs_de_propuesta(mensaje):
    """[(nombre, bytes)] de los PDF adjuntos que parecen una propuesta (por el nombre o por el contenido)."""
    salida = []
    for parte in mensaje.iter_attachments():
        nombre = parte.get_filename() or ""
        tipo = parte.get_content_type()
        if not (nombre.lower().endswith(".pdf") or tipo == "application/pdf"):
            continue
        try:
            contenido = parte.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            continue
        if not contenido:
            continue
        if NO_ES_PROPUESTA.search(nombre) and not CODIGO.search(nombre):
            continue
        if NOMBRE_PROPUESTA.search(nombre) or CODIGO.search(leer_pdf(contenido).get("codigo") or ""):
            salida.append((nombre or "propuesta.pdf", contenido))
    return salida


def _destinatarios(mensaje):
    campos = [str(mensaje.get(c) or "") for c in ("to", "cc")]
    return [d.strip().lower() for _, d in getaddresses(campos) if d and "@" in d]


def empresa_probable(nit, destinatarios, cliente_texto):
    from accounts.models import Empresa

    from . import clientes

    digitos = re.sub(r"\D", "", nit or "")[:9]
    if len(digitos) >= 8:
        for e in _empresas_clientes().filter(nit__isnull=False).exclude(nit=""):
            if re.sub(r"\D", "", e.nit or "")[:9] == digitos:
                return e
    for d in destinatarios:
        if clientes.es_interno(d):
            continue
        empresas = [e for e in clientes.empresas_del_remitente(d) if not e.es_del_grupo]
        if empresas:
            return empresas[0]
    buscadas = _palabras(cliente_texto)
    if buscadas:
        mejor, puntos = None, 0
        for e in _empresas_clientes():
            p = len(buscadas & _palabras(e.razon_social or ""))
            if p > puntos:
                mejor, puntos = e, p
        return mejor
    return None


def ticket_probable(datos, empresa, asunto, cuerpo):
    """(ticket, motivo) o (None, '')."""
    from comercial.models import FichaComercial as F
    from comercial.models import PropuestaVersion
    from tickets.models import Ticket

    radicados = set(datos.get("radicados") or []) | {r.upper() for r in RADICADO.findall(f"{asunto} {cuerpo}")}
    for r in sorted(radicados):
        t = Ticket.objects.filter(radicado=r).first()
        if t:
            return t, f"el correo o el PDF nombra el radicado {r}"
    codigo = datos.get("codigo") or ""
    if codigo:
        proyecto = codigo.rsplit("-V", 1)[0]
        v = PropuestaVersion.objects.filter(codigo__istartswith=proyecto).select_related("ficha__ticket").order_by("-numero").first()
        if v:
            return v.ficha.ticket, f"es una versión del proyecto {proyecto}, ya registrado en este ticket"
    if empresa is None:
        return None, ""
    activas = [F.Etapa.GESTION, F.Etapa.LEVANTAMIENTO, F.Etapa.ELABORANDO, F.Etapa.AJUSTES, F.Etapa.ENVIADA]
    candidatos = list(Ticket.objects.filter(empresa=empresa).exclude(estado__in=Ticket.ESTADOS_FINALES)
                      .filter(Q(ficha__etapa__in=activas) | Q(ficha__isnull=True)).select_related("ficha")
                      .order_by("-creado")[:30])
    if not candidatos:
        return None, ""
    objeto = _palabras(f"{datos.get('objeto')} {datos.get('sede')} {asunto}")

    def puntaje(t):
        espera = 2 if getattr(t, "ficha", None) and t.ficha.etapa in (F.Etapa.ELABORANDO, F.Etapa.AJUSTES) else (
            1 if getattr(t, "ficha", None) else 0)
        parecido = len(objeto & _palabras(f"{t.asunto or ''} {t.sede or ''} {(t.descripcion or '')[:300]}"))
        return (parecido + espera, t.creado)

    mejor = max(candidatos, key=puntaje)
    return mejor, ("el ticket de este cliente que más se parece" if puntaje(mejor)[0] else "el ticket comercial más reciente del cliente")


def registrar(mensaje, marca, carpeta="", remitente="", asunto="", cuerpo="", enviada=None):
    """Registra las propuestas adjuntas del mensaje. Devuelve la lista de PropuestaCorreo creadas."""
    from comercial.models import PropuestaVersion

    from .models import PropuestaCorreo

    creadas = []
    destinatarios = _destinatarios(mensaje)
    for nombre, contenido in pdfs_de_propuesta(mensaje):
        huella = hashlib.sha256(f"{marca}|{nombre}|{len(contenido)}".encode()).hexdigest()
        if PropuestaCorreo.objects.filter(huella=huella).exists():
            continue
        datos = leer_pdf(contenido)
        # La misma propuesta enviada otra vez (a otro contacto, o reenviada): se deja la primera
        if datos["codigo"] and PropuestaCorreo.objects.filter(codigo__iexact=datos["codigo"]).exists():
            continue
        empresa = empresa_probable(datos["nit"], destinatarios, datos["cliente"])
        ticket, motivo = ticket_probable(datos, empresa, asunto, cuerpo)
        existente = PropuestaVersion.objects.filter(codigo__iexact=datos["codigo"]).first() if datos["codigo"] else None
        from .procesar import sin_emojis

        asunto, cuerpo, nombre_limpio = sin_emojis(asunto), sin_emojis(cuerpo or ""), sin_emojis(nombre)
        datos = {k: sin_emojis(v) for k, v in datos.items()}
        with transaction.atomic():
            pc = PropuestaCorreo(
                huella=huella, carpeta=carpeta[:120], asunto=asunto[:300], remitente=remitente[:254],
                destinatarios=", ".join(destinatarios)[:500], enviada=enviada or timezone.now(), cuerpo=(cuerpo or "")[:4000],
                nombre_archivo=nombre_limpio[:200], codigo=datos["codigo"], valor=datos["valor"], cliente_texto=datos["cliente"],
                nit=datos["nit"], objeto=datos["objeto"], empresa=empresa or (ticket.empresa if ticket else None),
                ticket=ticket, motivo=motivo[:200])
            if existente:  # ya estaba en la plataforma: se deja como hecha, sin duplicar la versión
                pc.estado, pc.version, pc.ticket = PropuestaCorreo.Estado.ASIGNADA, existente, existente.ficha.ticket
                pc.motivo = "ya estaba registrada en la plataforma"
            pc.archivo.save(re.sub(r"[^\w.-]", "_", nombre_limpio)[:120] or "propuesta.pdf", ContentFile(contenido), save=False)
            pc.save()
        creadas.append(pc)
    return creadas


def asignar(pc, ticket, usuario):
    """Deja la propuesta como versión enviada del ticket (con su PDF), sin enviarle nada al cliente."""
    from accounts.models import Usuario
    from comercial.models import FichaComercial as F
    from comercial.models import PropuestaVersion
    from tickets.models import Adjunto, Seguimiento, Ticket

    from .models import PropuestaCorreo

    with transaction.atomic():
        ficha, _ = F.objects.get_or_create(ticket=ticket, defaults={"etapa": F.Etapa.ELABORANDO})
        autor = Usuario.objects.filter(email__iexact=pc.remitente).exclude(rol=Usuario.Rol.CLIENTE).first() or usuario
        valor_txt = f" por ${pc.valor:,.0f} antes de IVA".replace(",", ".") if pc.valor else ""
        seg = Seguimiento.objects.create(
            ticket=ticket, autor=autor, tipo=Seguimiento.Tipo.COMENTARIO, interno=False,
            mensaje=(f"Propuesta económica {pc.codigo}{valor_txt}" if pc.codigo else f"Propuesta económica{valor_txt}")
                    + f", enviada por correo el {timezone.localtime(pc.enviada):%d/%m/%Y}. Puede descargarla aquí.")
        with pc.archivo.open("rb") as f:
            contenido = f.read()
        adjunto = Adjunto(ticket=ticket, seguimiento=seg, nombre_original=pc.nombre_archivo[:255] or "propuesta.pdf",
                          tamano=len(contenido), subido_por=autor, es_propuesta=True)
        adjunto.archivo.save(pc.nombre_archivo or "propuesta.pdf", ContentFile(contenido), save=False)
        adjunto.save()
        numero = (ficha.versiones.order_by("-numero").values_list("numero", flat=True).first() or 0) + 1
        version = PropuestaVersion.objects.create(
            ficha=ficha, numero=numero, codigo=pc.codigo[:40], valor=pc.valor, archivo=adjunto, enviada_por=autor,
            enviada=pc.enviada, entregada_cliente=timezone.localtime(pc.enviada).date(), entregada_por=autor)
        if ficha.etapa in (F.Etapa.GESTION, F.Etapa.LEVANTAMIENTO, F.Etapa.ELABORANDO, F.Etapa.AJUSTES):
            ficha.etapa = F.Etapa.ENVIADA
            ficha.fecha_envio = pc.enviada
        if pc.valor:
            ficha.valor_propuesta = pc.valor
        ficha.save()
        if ficha.etapa == F.Etapa.ENVIADA and ticket.estado not in Ticket.ESTADOS_FINALES:
            ticket.estado = Ticket.Estado.PROPUESTA_ENVIADA
        ticket.save(update_fields=["estado", "actualizado"])
        pc.estado, pc.ticket, pc.version = PropuestaCorreo.Estado.ASIGNADA, ticket, version
        pc.gestionado_por, pc.gestionado = usuario, timezone.now()
        pc.save(update_fields=["estado", "ticket", "version", "gestionado_por", "gestionado"])
    return version


def por_asignar():
    from django.db import DatabaseError

    from .models import PropuestaCorreo
    try:
        return PropuestaCorreo.objects.filter(estado=PropuestaCorreo.Estado.NUEVA).count()
    except DatabaseError:
        return 0
