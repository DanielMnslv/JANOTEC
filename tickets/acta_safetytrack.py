"""Crear el acta de la plataforma desde el PDF de un acta de SafetyTrack (23/12/2026).

Las actas que se hicieron en SafetyTrack (FORMULARIO No.43003 - ACTA SOPORTE V1) traen lo mismo que la nuestra: ciudad,
cliente, sede, actividad, sistema, diagnóstico, cada equipo con marca, serial, cantidad y observaciones, resultado,
técnico, quien recibió y las fotos. Aquí se lee el PDF y se arma el acta con el mismo número de SafetyTrack, ligada
al ticket, con el PDF como acta original y las fotos como evidencias; así no hay que transcribir nada.
"""
import hashlib
import logging
import re
import unicodedata
from datetime import datetime

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

log = logging.getLogger(__name__)

ETIQUETAS = [
    "Ciudad", "Cliente", "Sede", "Actividad realizada", "Mantenimiento del sistema de:", "Diagnóstico",
    "Relación de equipos", "Equipos", "Marca del equipo", "Serial del equipo", "Cantidad", "Observaciones del equipo",
    "Foto del equipo", "Resultado del mantenimiento", "Observaciones del resultado del soporte", "Asistentes",
    "Apellidos y nombres del técnico", "Cargo", "Firma del técnico", "Apellidos y nombres representante del cliente",
    "Cargo representante del cliente", "Firma Representante del cliente", "Copia correo a",
]
RESULTADOS = {"solucionado parcialmente": "parcial", "solucionado": "solucionado", "recomendaciones": "recomendaciones"}
NO_APLICA = {"no aplica", "n/a", "na", "no", "-", "—"}


_IP_TOKEN = re.compile(r"(?:\d{1,3}\.){2,3}\d{1,3}")  # también las mal escritas: «192.168.061»
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
# «cámara IP» no es sensible; «contraseñas y IP», «direcciones IP» sí (y cualquier texto que sin_credenciales cambie)
_SENSIBLE = re.compile(r"contrase|password|credencial|direcci(?:o|ó)n(?:es)? ip|\bips\b|\by ip\b", re.I)
_PALABRA_CLAVE = re.compile(r"(?:contrase(?:ñ|n)as?|claves?|password|passw|pass|pin|c(?:o|ó)digo)", re.I)
_RELLENO = {"de", "del", "la", "el", "los", "las", "y", "e", "es", "para", "del", "nvr", "dvr", "nrv", "xvr", "cámaras",
            "camaras", "cámara", "camara", "verificación", "verificacion", "acceso", "hik-connet", "hik-connect",
            "hikconnect", "hikconnet", "app", "grabador", "equipo", "equipos", "registro", "dispositivo", "dispositivos"}


def _parece_clave(palabra, tras_clave=True):
    """«Jano2023», «Inparme2023», «Abc#12»: letras con números o símbolos; tras «contraseña» también un PIN."""
    tiene_letra = any(c.isalpha() for c in palabra)
    tiene_numero = any(c.isdigit() for c in palabra)
    simbolo = any(c in "@#$%&*!?+_" for c in palabra)
    if len(palabra) < 4:
        return False
    if tiene_letra and (tiene_numero or simbolo):
        return True
    return tras_clave and tiene_numero and palabra.isdigit()


def sin_credenciales(texto):
    """Las contraseñas, usuarios e IP de los equipos no van al cliente ni al informe:
    «Contraseña NVR Jano2023» → «Contraseña NVR [reservada]»; «IP 192.168.1.21» → «IP [reservada]»;
    «Usuario: admin CONTRASEÑA NVR: Janotec3258» → «Usuario: [reservada] CONTRASEÑA NVR: [reservada]»;
    «192.168.0.63 Inparme2023.» → «[reservada] [reservada].» (la clave que va pegada a una IP)."""
    if not texto:
        return texto
    partes = re.split(r"(\s+)", texto)
    quedan, modo, tras_ip = 0, "", False
    for i, p in enumerate(partes):
        if not p or p.isspace():
            continue
        limpio = p.strip(".,;:=()[]\"'")
        bajo = limpio.lower()
        if limpio and _IP_TOKEN.fullmatch(limpio):
            partes[i] = p.replace(limpio, "[reservada]")
            tras_ip = True
            continue
        if bajo and _PALABRA_CLAVE.fullmatch(bajo):
            quedan, modo, tras_ip = 4, "clave", False
            continue
        if bajo in ("usuario", "usuarios", "user"):
            quedan, modo, tras_ip = 3, "usuario", False
            continue
        if tras_ip and limpio and _parece_clave(limpio, tras_clave=False):
            partes[i] = p.replace(limpio, "[reservada]")
            tras_ip = False
            continue
        tras_ip = False
        if quedan:
            quedan -= 1
            if not limpio or bajo in _RELLENO:
                continue
            if modo == "usuario" or _parece_clave(limpio):
                partes[i] = p.replace(limpio, "[reservada]")
                quedan = 0
    return "".join(partes)


PUBLICO_SENSIBLE = ("Se registraron las credenciales de acceso y las direcciones IP de los equipos. Es información "
                    "reservada: la conserva JANOTEC y se entrega al cliente solo por un canal seguro.")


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
    firmantes = [l for l in (valor("Firma del técnico", lista=True) or [[]])[0] if l.strip()]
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
        "firmantes_tecnicos": firmantes,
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
        elif contexto == "firma_tecnico" and not foto and len(firmas.get("tecnicos", [])) < 2:
            firmas.setdefault("tecnicos", []).append(_imagen(valor))
            firmas.setdefault("firma_tecnico", firmas["tecnicos"][0])
        elif contexto == "firma_cliente" and contexto not in firmas:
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
    from .models import ActaSoporte, DatoReservado, EquipoActa, EvidenciaActa, FirmaActa, FotoEquipo, Seguimiento

    datos = leer(archivo)
    # 24/12/2026: lo original (con contraseñas e IP) se guarda completo como dato reservado, solo para el personal
    # de JANOTEC; los campos del acta, que ven el cliente, el PDF del acta y el informe, quedan con «[reservada]».
    reservados_texto = []
    for campo, titulo in (("diagnostico", "Diagnóstico"), ("observaciones", "Observaciones del resultado")):
        tapado = sin_credenciales(datos[campo])
        if tapado != datos[campo]:
            reservados_texto.append((titulo, datos[campo]))
        datos[campo] = tapado
    for campo in ("actividad", "sistema"):
        datos[campo] = sin_credenciales(datos[campo])
    avisos_credenciales = False
    for e in datos["equipos"]:
        original = {c: e[c] for c in ("equipo", "marca", "serial", "cantidad", "observaciones")}
        for campo in ("equipo", "serial", "observaciones", "marca"):
            e[campo] = sin_credenciales(e[campo])
        e["sensible"] = (bool(_SENSIBLE.search(f"{original['equipo']} {original['serial']} {original['observaciones']}"))
                         or any(original[c] != e[c] for c in ("equipo", "serial", "observaciones", "marca")))
        e["original"] = original
        avisos_credenciales |= e["sensible"]
    existente = ActaSoporte.objects.filter(numero=datos["numero"]).select_related("ticket").first()
    if existente and existente.ticket_id and existente.ticket_id != ticket.pk:
        raise ValueError(f"El acta N.º {datos['numero']} ya está vinculada a {existente.ticket.radicado}.")
    # Si ya está en este ticket se vuelve a cargar completa (p. ej. después de una mejora del lector): se reemplaza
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
        acta.reservados.all().delete()
        for titulo, texto in reservados_texto:
            DatoReservado.objects.create(acta=acta, titulo=titulo, texto=texto)
        n_fotos = 0
        for i, e in enumerate(datos["equipos"]):
            equipo = EquipoActa.objects.create(
                acta=acta, clase=_clase(f"{e['equipo']} {e['observaciones']}"), equipo=e["equipo"][:150],
                marca=e["marca"][:100], serial=e["serial"][:100], cantidad=e["cantidad"][:20],
                observaciones=PUBLICO_SENSIBLE if e.get("sensible") else e["observaciones"])
            fotos_eq = datos["fotos_equipos"][i] if i < len(datos["fotos_equipos"]) else []
            if e.get("sensible"):
                o = e["original"]
                DatoReservado.objects.create(
                    acta=acta, equipo=equipo, titulo=o["equipo"][:200] or "Equipo",
                    texto="\n".join(x for x in (f"Marca: {o['marca']}" if o["marca"] else "",
                                                 f"Serial: {o['serial']}" if o["serial"] else "",
                                                 f"Cantidad: {o['cantidad']}" if o["cantidad"] else "",
                                                 o["observaciones"]) if x))
                for j, (nombre, contenido) in enumerate(fotos_eq, 1):
                    DatoReservado.objects.create(acta=acta, equipo=equipo, titulo=f"{o['equipo'][:60]} · foto {j}",
                                                 nombre_original=f"{o['equipo'][:60]} {j}"[:255],
                                                 archivo=ContentFile(contenido, name=f"st{acta.numero}_r{i + 1}_{j}.jpg"))
                fotos_eq = []  # pantallas con contraseñas e IP: solo como datos reservados (personal JANOTEC)
            for j, (nombre, contenido) in enumerate(fotos_eq, 1):
                FotoEquipo.objects.create(equipo=equipo, nombre_original=f"{e['equipo'][:60]} {j}"[:255],
                                          archivo=ContentFile(contenido, name=f"st{acta.numero}_e{i + 1}_{j}.jpg"))
                n_fotos += 1
        tecnicos = datos["firmas"].get("tecnicos", [])
        nombres = datos["firmantes_tecnicos"] or [acta.tecnico_texto]
        for k, (nombre_img, contenido) in enumerate(tecnicos[:2]):
            nombre = nombres[k] if k < len(nombres) else (acta.tecnico_texto if k == 0 else "")
            if nombre:
                FirmaActa.objects.create(acta=acta, rol=FirmaActa.Rol.TECNICO if k == 0 else FirmaActa.Rol.ACOMPANANTE,
                                         nombre=nombre[:150], cargo=(datos["cargo_tecnico"] if k == 0 else "")[:150],
                                         imagen=ContentFile(contenido, name=f"st{acta.numero}_tecnico{k + 1}.png"))
        if "firma_cliente" in datos["firmas"] and datos["recibio"]:
            FirmaActa.objects.create(acta=acta, rol=FirmaActa.Rol.CLIENTE, nombre=datos["recibio"][:150],
                                     cargo=datos["cargo_recibio"][:150],
                                     imagen=ContentFile(datos["firmas"]["firma_cliente"][1], name=f"st{acta.numero}_cliente.png"))
        if len(nombres) > 1:
            acta.tecnico_texto = ", ".join(nombres[:2])[:150]
            acta.save(update_fields=["tecnico_texto"])
        if datos["ubicacion"]:
            EvidenciaActa.objects.create(acta=acta, etapa=EvidenciaActa.Etapa.RESULTADO, subido_por=usuario,
                                         nombre_original="Ubicación de la visita.png",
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
    if avisos_credenciales:
        avisos.append("El acta trae contraseñas o IP de los equipos: quedaron completas, con sus fotos, en «Credenciales y "
                      "datos de red» del acta (solo las ve el personal de JANOTEC). El cliente y el informe las ven como "
                      "«[reservada]».")
    if not tecnico:
        avisos.append(f"No se encontró en la plataforma al técnico «{acta.tecnico_texto}»: quedó escrito tal cual.")
    # 26/12/2026: revisión de redacción, ortografía y contradicciones (no detiene la importación si falla)
    try:
        from .revision_acta import revisar

        acta.revision = {}  # recargada desde el PDF: los equipos son nuevos, la revisión empieza de cero
        r = revisar(acta, usuario)
        if r.get("cambios") or r.get("alertas"):
            avisos.append(f"Revisión del acta: se corrigió la redacción de {len(r['cambios'])} campo(s) y hay "
                          f"{len(r['alertas'])} punto(s) por revisar. Véalos en «Revisión del acta» antes del informe.")
    except Exception:  # noqa: BLE001
        log.exception("No se pudo revisar el acta %s", acta.numero)
    return acta, avisos
