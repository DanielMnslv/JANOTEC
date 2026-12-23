"""Crear el acta de la plataforma desde el PDF de un acta de SafetyTrack (23/12/2026).

Las actas que se hicieron en SafetyTrack (FORMULARIO No.43003 - ACTA SOPORTE V1) traen lo mismo que la nuestra: ciudad,
cliente, sede, actividad, sistema, diagnóstico, cada equipo con marca, serial, cantidad y observaciones, resultado,
técnico, quien recibió y las fotos. Aquí se lee el PDF y se arma el acta con el mismo número de SafetyTrack, ligada
al ticket, con el PDF como acta original y las fotos como evidencias; así no hay que transcribir nada.
"""
import hashlib
import re
import unicodedata
from datetime import datetime

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

ETIQUETAS = [
    "Ciudad", "Cliente", "Sede", "Actividad realizada", "Mantenimiento del sistema de:", "Diagnóstico",
    "Relación de equipos", "Equipos", "Marca del equipo", "Serial del equipo", "Cantidad", "Observaciones del equipo",
    "Foto del equipo", "Resultado del mantenimiento", "Observaciones del resultado del soporte", "Asistentes",
    "Apellidos y nombres del técnico", "Cargo", "Firma del técnico", "Apellidos y nombres representante del cliente",
    "Cargo representante del cliente", "Firma Representante del cliente", "Copia correo a",
]
RESULTADOS = {"solucionado parcialmente": "parcial", "solucionado": "solucionado", "recomendaciones": "recomendaciones"}
NO_APLICA = {"no aplica", "n/a", "na", "no", "-", "—"}


class ActaIlegible(Exception):
    """El PDF no es un acta de SafetyTrack que se pueda leer."""


def _llano(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto or "") if unicodedata.category(c) != "Mn").lower().strip()


def _lineas(lector):
    lineas = []
    for pagina in lector.pages:
        for linea in (pagina.extract_text() or "").splitlines():
            linea = " ".join(linea.split())
            if linea and not re.fullmatch(r"\d+\s*/\s*\d+", linea) and linea != "Powered by TCPDF (www.tcpdf.org)":
                lineas.append(linea)
    return lineas


def leer(archivo):
    """Los datos del acta de SafetyTrack. Lanza ActaIlegible si no lo es."""
    from pypdf import PdfReader

    try:
        archivo.seek(0)
        lector = PdfReader(archivo)
        lineas = _lineas(lector)
    except Exception as e:  # noqa: BLE001
        raise ActaIlegible("No se pudo leer el PDF.") from e
    texto = "\n".join(lineas)
    numero = re.search(r"FORMULARIO\s*No\.?\s*(\d{4,7})", texto, re.I)
    if not numero:
        raise ActaIlegible("El PDF no parece un acta de SafetyTrack (no trae «FORMULARIO No.»).")
    fecha = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2})?)", texto)
    gestor = re.search(r"USUARIO GESTOR:\s*\n?(.+?)\n(?:(.+?)\n)?FECHA ELABORACI", texto, re.I | re.S)

    # se parte el texto por etiquetas: cada valor es lo que hay hasta la siguiente
    etiquetas = {_llano(e).rstrip(":").strip(): e for e in ETIQUETAS}
    bloques, actual = [], None
    for linea in lineas:
        clave = _llano(linea).rstrip(":").strip()
        if clave in etiquetas:
            actual = [etiquetas[clave], []]
            bloques.append(actual)
        elif actual:
            actual[1].append(linea)

    def valor(etiqueta, lista=False):
        vals = [" ".join(v).strip() if not lista else v for e, v in bloques if e == etiqueta]
        return vals

    equipos, eq = [], None
    for e, v in bloques:
        contenido = " ".join(v).strip()
        if e == "Equipos":
            eq = {"equipo": contenido, "marca": "", "serial": "", "cantidad": "", "observaciones": ""}
            equipos.append(eq)
        elif eq is not None and e in ("Marca del equipo", "Serial del equipo", "Cantidad", "Observaciones del equipo"):
            campo = {"Marca del equipo": "marca", "Serial del equipo": "serial", "Cantidad": "cantidad",
                     "Observaciones del equipo": "observaciones"}[e]
            eq[campo] = "" if _llano(contenido) in NO_APLICA else contenido
        elif e == "Resultado del mantenimiento":
            eq = None

    def primero(etiqueta):
        vals = valor(etiqueta)
        return vals[0] if vals else ""

    resultado_texto = _llano(primero("Resultado del mantenimiento"))
    resultado = next((v for k, v in RESULTADOS.items() if resultado_texto.startswith(k)), "")
    cargos = valor("Cargo")
    tecnico = primero("Apellidos y nombres del técnico")
    nombre_gestor = " ".join(p for p in (gestor.groups() if gestor else ()) if p).strip()
    actividades = [a for a in valor("Actividad realizada", lista=True)[0]] if valor("Actividad realizada") else []

    return {
        "numero": int(numero.group(1)),
        "fecha": datetime.fromisoformat(f"{fecha.group(1)} {fecha.group(2)}") if fecha else None,
        "gestor": nombre_gestor,
        "ciudad": primero("Ciudad"),
        "cliente": primero("Cliente"),
        "sede": primero("Sede"),
        "actividad": ", ".join(actividades)[:200],
        "sistema": primero("Mantenimiento del sistema de:")[:60],
        "diagnostico": primero("Diagnóstico"),
        "equipos": [e for e in equipos if e["equipo"] or e["observaciones"]],
        "resultado": resultado,
        "observaciones": primero("Observaciones del resultado del soporte"),
        "tecnico": tecnico or nombre_gestor,
        "cargo_tecnico": cargos[0] if cargos else "",
        "recibio": primero("Apellidos y nombres representante del cliente")[:150],
        "cargo_recibio": primero("Cargo representante del cliente")[:150],
        "copia_correo": primero("Copia correo a")[:500],
        "fotos": _fotos(lector),
    }


def _fotos(lector, maximo=30):
    """Las fotos del acta (JPEG grandes); los logos, firmas y máscaras son PNG y quedan por fuera."""
    vistas, fotos = set(), []
    for pagina in lector.pages:
        for imagen in pagina.images:
            if not imagen.name.lower().endswith((".jpg", ".jpeg")) or len(imagen.data) < 20_000:
                continue
            huella = hashlib.md5(imagen.data).hexdigest()
            if huella in vistas:
                continue
            vistas.add(huella)
            fotos.append((imagen.name, imagen.data))
            if len(fotos) >= maximo:
                return fotos
    return fotos


def tecnico_de(nombre):
    """El usuario de la plataforma que corresponde al nombre del técnico («Alberto Espinosa», «ESPINOSA CALDERON
    JORGE ALBERTO»): el que comparte más palabras del nombre (al menos dos)."""
    from accounts.models import Usuario

    palabras = set(_llano(nombre).split())
    mejor, puntos = None, 1
    for u in Usuario.objects.filter(is_active=True).exclude(first_name=""):
        comunes = len(palabras & set(_llano(f"{u.first_name} {u.last_name}").split()))
        if comunes > puntos:
            mejor, puntos = u, comunes
    return mejor


def _clase(observaciones):
    from .models import EquipoActa

    if re.search(r"reempla|cambio|instal|nuev|suministr", _llano(observaciones)):
        return EquipoActa.Clase.UTILIZADO
    return EquipoActa.Clase.INTERVENIDO


def crear(ticket, archivo, usuario):
    """Crea (o completa, si ya estaba importada sin ticket) el acta de SafetyTrack y la liga al ticket.
    Devuelve (acta, avisos). Lanza ActaIlegible o ValueError con el motivo si no se puede."""
    from .models import ActaSoporte, EquipoActa, EvidenciaActa, Seguimiento

    datos = leer(archivo)
    existente = ActaSoporte.objects.filter(numero=datos["numero"]).select_related("ticket").first()
    if existente and existente.ticket_id and existente.ticket_id != ticket.pk:
        raise ValueError(f"El acta N.º {datos['numero']} ya está vinculada a {existente.ticket.radicado}.")
    if existente and existente.ticket_id == ticket.pk and existente.equipos.exists():
        raise ValueError(f"El acta N.º {datos['numero']} ya está en este ticket.")
    avisos = []
    if datos["cliente"] and _llano(datos["cliente"]).split()[0] not in _llano(ticket.empresa.razon_social):
        avisos.append(f"El acta dice cliente «{datos['cliente']}» y el ticket es de «{ticket.empresa}».")
    tecnico = tecnico_de(datos["tecnico"]) or tecnico_de(datos["gestor"])
    fecha = timezone.make_aware(datos["fecha"]) if datos["fecha"] else timezone.now()

    with transaction.atomic():
        acta = existente or ActaSoporte(numero=datos["numero"])
        acta.fecha = fecha
        acta.empresa = ticket.empresa
        acta.sede = ticket.sede
        acta.sede_texto = datos["sede"][:200]
        acta.ciudad = datos["ciudad"][:100] or (ticket.sede.ciudad if ticket.sede else "")
        acta.tecnico = tecnico
        acta.tecnico_texto = (datos["tecnico"] or datos["gestor"])[:150]
        acta.actividad = datos["actividad"]
        acta.sistema = datos["sistema"]
        acta.modalidad = ActaSoporte.Modalidad.PRESENCIAL
        acta.diagnostico = datos["diagnostico"]
        acta.resultado = datos["resultado"]
        acta.observaciones = datos["observaciones"]
        acta.recibio = datos["recibio"]
        acta.cargo_recibio = datos["cargo_recibio"]
        acta.copia_correo = datos["copia_correo"]
        acta.origen = ActaSoporte.Origen.SAFETYTRACK
        acta.ticket = ticket
        acta.save()
        archivo.seek(0)
        acta.pdf_original.save(f"ACTA_SOPORTE_{acta.numero}.pdf", ContentFile(archivo.read()), save=True)
        acta.equipos.all().delete()
        for e in datos["equipos"]:
            EquipoActa.objects.create(acta=acta, clase=_clase(f"{e['equipo']} {e['observaciones']}"), equipo=e["equipo"][:150],
                                      marca=e["marca"][:100], serial=e["serial"][:100], cantidad=e["cantidad"][:20],
                                      observaciones=e["observaciones"])
        for i, (nombre, contenido) in enumerate(datos["fotos"], 1):
            EvidenciaActa.objects.create(acta=acta, etapa=EvidenciaActa.Etapa.RESULTADO, subido_por=usuario,
                                         nombre_original=f"foto_{i}_{nombre}"[:255],
                                         archivo=ContentFile(contenido, name=f"st{acta.numero}_{i}.jpg"))
        Seguimiento.objects.create(
            ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
            mensaje=(f"Se cargó el acta N.º {acta.numero} de SafetyTrack ({timezone.localtime(fecha):%d/%m/%Y}, "
                     f"{acta.tecnico_texto}) desde su PDF: {len(datos['equipos'])} equipo(s) y {len(datos['fotos'])} foto(s)."
                     + (" " + " ".join(avisos) if avisos else "")))
        ticket.save(update_fields=["actualizado"])
    if not tecnico:
        avisos.append(f"No se encontró en la plataforma al técnico «{acta.tecnico_texto}»: quedó escrito tal cual.")
    return acta, avisos
