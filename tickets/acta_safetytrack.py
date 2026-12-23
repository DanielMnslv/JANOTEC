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

    fotos_equipos, firmas, ubicacion, sueltas = _fotos_y_firmas(lector)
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
        "fotos_equipos": fotos_equipos, "firmas": firmas, "ubicacion": ubicacion, "fotos": sueltas,
    }


def _recorrido(lector):
    """Lo que se dibuja en cada página, de arriba abajo: las etiquetas del formato y las imágenes. Así cada foto queda
    con su equipo (las que siguen a su «Foto del equipo»), cada firma con quien firma y el mapa con la ubicación."""
    claves = {_llano(e).rstrip(":").strip(): e for e in ETIQUETAS}
    eventos = []
    for pagina in lector.pages:
        imagenes = {"/" + im.name.rsplit(".", 1)[0]: im for im in pagina.images}
        propios = []

        def operador(op, args, cm, tm, propios=propios):
            if op == b"Do" and args and str(args[0]) in imagenes:
                propios.append((cm[5] + cm[3], "imagen", imagenes[str(args[0])]))

        def texto(t, cm, tm, fuente, tamano, propios=propios):
            clave = _llano(t).rstrip(":").strip()
            if clave in claves or clave.startswith("ubicaci"):
                propios.append((tm[5] * (cm[3] or 1) + cm[5], "etiqueta", claves.get(clave, "Ubicación")))

        try:
            pagina.extract_text(visitor_operand_before=operador, visitor_text=texto)
        except Exception:  # noqa: BLE001
            continue
        eventos += [(tipo, valor) for _, tipo, valor in sorted(propios, key=lambda e: -e[0])]
    return eventos


def _imagen(im):
    """(nombre, bytes) de una imagen del PDF: las fotos tal cual (JPEG); firmas y mapa como PNG con su transparencia."""
    if im.name.lower().endswith((".jpg", ".jpeg")):
        return im.name, im.data
    import io
    buf = io.BytesIO()
    im.image.save(buf, format="PNG")
    return im.name.rsplit(".", 1)[0] + ".png", buf.getvalue()


def _fotos_y_firmas(lector):
    """Fotos de cada equipo (en orden), firmas del técnico y del cliente, el mapa de la ubicación y fotos sueltas."""
    por_equipo, firmas, sueltas, ubicacion = [], {}, [], None
    vistas, contexto = set(), None
    for tipo, valor in _recorrido(lector):
        if tipo == "etiqueta":
            if valor == "Equipos":
                por_equipo.append([])
                contexto = None
            elif valor == "Foto del equipo":
                contexto = "equipo"
            elif valor == "Firma del técnico":
                contexto = "firma_tecnico"
            elif valor == "Firma Representante del cliente":
                contexto = "firma_cliente"
            elif valor == "Ubicación":
                contexto = "ubicacion"
            elif valor in ("Resultado del mantenimiento", "Asistentes", "Copia correo a"):
                contexto = "ubicacion" if valor == "Copia correo a" else None
            continue
        huella = hashlib.md5(valor.data).hexdigest()
        if huella in vistas:
            continue
        foto = valor.name.lower().endswith((".jpg", ".jpeg")) and len(valor.data) >= 20_000
        if contexto == "equipo" and foto and por_equipo:
            por_equipo[-1].append(_imagen(valor))
        elif contexto in ("firma_tecnico", "firma_cliente") and contexto not in firmas:
            firmas[contexto] = _imagen(valor)
        elif contexto == "ubicacion" and ubicacion is None and not foto:
            ubicacion = _imagen(valor)
        elif foto:
            sueltas.append(_imagen(valor))
        else:
            continue  # logos y marcas del formato
        vistas.add(huella)
    return por_equipo, firmas, ubicacion, sueltas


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
    from .models import ActaSoporte, EquipoActa, EvidenciaActa, FirmaActa, FotoEquipo, Seguimiento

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
        acta.firmas.all().delete()
        acta.evidencias.all().delete()
        n_fotos = 0
        for i, e in enumerate(datos["equipos"]):
            equipo = EquipoActa.objects.create(
                acta=acta, clase=_clase(f"{e['equipo']} {e['observaciones']}"), equipo=e["equipo"][:150],
                marca=e["marca"][:100], serial=e["serial"][:100], cantidad=e["cantidad"][:20], observaciones=e["observaciones"])
            for j, (nombre, contenido) in enumerate(datos["fotos_equipos"][i] if i < len(datos["fotos_equipos"]) else [], 1):
                FotoEquipo.objects.create(equipo=equipo, nombre_original=f"{e['equipo'][:60]} {j}"[:255],
                                          archivo=ContentFile(contenido, name=f"st{acta.numero}_e{i + 1}_{j}.jpg"))
                n_fotos += 1
        for rol, clave, nombre, cargo in (
                (FirmaActa.Rol.TECNICO, "firma_tecnico", acta.tecnico_texto, datos["cargo_tecnico"]),
                (FirmaActa.Rol.CLIENTE, "firma_cliente", datos["recibio"], datos["cargo_recibio"])):
            if clave in datos["firmas"] and nombre:
                FirmaActa.objects.create(acta=acta, rol=rol, nombre=nombre[:150], cargo=(cargo or "")[:150],
                                         imagen=ContentFile(datos["firmas"][clave][1], name=f"st{acta.numero}_{clave}.png"))
        if datos["ubicacion"]:
            EvidenciaActa.objects.create(acta=acta, etapa=EvidenciaActa.Etapa.RESULTADO, subido_por=usuario,
                                         nombre_original="Ubicación de la visita (mapa del acta)",
                                         archivo=ContentFile(datos["ubicacion"][1], name=f"st{acta.numero}_ubicacion.png"))
        for i, (nombre, contenido) in enumerate(datos["fotos"], 1):
            EvidenciaActa.objects.create(acta=acta, etapa=EvidenciaActa.Etapa.RESULTADO, subido_por=usuario,
                                         nombre_original=f"foto_{i}_{nombre}"[:255],
                                         archivo=ContentFile(contenido, name=f"st{acta.numero}_{i}.jpg"))
        Seguimiento.objects.create(
            ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
            mensaje=(f"Se cargó el acta N.º {acta.numero} de SafetyTrack ({timezone.localtime(fecha):%d/%m/%Y}, "
                     f"{acta.tecnico_texto}) desde su PDF: {len(datos['equipos'])} equipo(s), {n_fotos + len(datos['fotos'])} foto(s) "
                     f"y {len(datos['firmas'])} firma(s)."
                     + (" " + " ".join(avisos) if avisos else "")))
        ticket.save(update_fields=["actualizado"])
    if not tecnico:
        avisos.append(f"No se encontró en la plataforma al técnico «{acta.tecnico_texto}»: quedó escrito tal cual.")
    return acta, avisos
