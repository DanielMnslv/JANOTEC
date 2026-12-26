"""Borrador del informe técnico armado a partir de las actas del ticket (plantilla, sin IA).

El texto sale de frases fijas llenadas con los datos del acta, y el anexo fotográfico se toma de las actas al generar
el PDF. Coordinación lo envía a dirección, que lo aprueba y se pasa a limpio.

Todo informe sigue el formato de JANOTEC, en este orden: introducción, actividades realizadas (lo que dice el acta),
tabla de equipos y materiales requeridos (lo que se propone), justificación, anexo de evidencias fotográficas y
conclusiones (qué se hizo, qué se propone y su alcance, con las recomendaciones y la garantía). Un informe solo
informativo, sin nada que proponer, no lleva la tabla.
"""
from io import BytesIO

from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image as ImagenPDF
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from comercial.pdf import BORDE, E, E_ETIQUETA, E_SECCION, GRIS, OLIVA, TINTE_VERDE, VERDE, _esc, _p

from .acta_safetytrack import sin_credenciales
from .models import ActaSoporte, EquipoActa, InformeBorrador

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
# Actividad del acta → cómo se nombra el trabajo en el informe, con su artículo («se realizó la instalación»)
TRABAJOS = {"desinstalación": "el desmonte", "instalación": "la instalación", "soporte": "el soporte técnico",
            "mantenimiento preventivo": "el mantenimiento preventivo", "ampliación o mejoramiento": "la ampliación y mejora",
            "reubicación o traslado": "la reubicación"}


def _fecha_larga(valor):
    """La fecha en palabras: «3 de noviembre de 2026»."""
    return f"{valor.day} de {MESES[valor.month - 1]} de {valor.year}"


def _y(partes):
    """Une las partes sin repetir ni vacías: «a, b y c»."""
    partes = [p for p in dict.fromkeys(partes) if p]
    return " y ".join([", ".join(partes[:-1]), partes[-1]]) if len(partes) > 1 else (partes[0] if partes else "")


def actas_del_ticket(ticket):
    """Las actas del ticket en orden de fecha, con sus equipos y fotos."""
    return list(ticket.actas.prefetch_related("equipos__fotos").order_by("fecha"))


_HECHO = __import__("re").compile(
    r"^(se (realiz|hizo|hace|efectu|dej|reemplaz|cambi|configur|instal|verific)|qued|el sistema qued)", __import__("re").I)
_CORRECCIONES = ((r"(\d)\s*volteos\b", r"\1 voltios"), (r"\bvolteos\b", "voltios"), (r"\bhik-?conn?et\b", "Hik-Connect"),
                 (r"\breemplaza de\b", "reemplazo de"), (r"\bse detecto\b", "se detectó"), (r"\s+,", ","), (r",(?=\S)", ", "), (r"\s{2,}", " "))
# 24/12/2026: varias actas en un informe: cada equipo va con su sistema (la batería de la alarma aunque el acta diga CCTV)
_EQ_ALARMA = __import__("re").compile(r"alarma|\bpir\b|sensor|\bpilas?\b|sirena|teclado|panel|mg ?5050|paradox|\bdsc\b|zona \d", __import__("re").I)
_EQ_CCTV = __import__("re").compile(r"c[aá]mara|\bnvr\b|\bdvr\b|\bxvr\b|grabador|disco|balun|\bip\b|hik", __import__("re").I)
_REQUIERE = __import__("re").compile(r"\b(se requiere|requieren?\b|se recomienda|recomend|se sugiere|es necesario|urgente|"
                                     r"pendiente|cotiza)", __import__("re").I)
_INICIOS = r"(?:Se |A petición|Según |Queda |Quedó |El sistema |Es necesario|Por solicitud|Además)"


def sistema_de(acta, equipo):
    """El sistema al que pertenece un equipo del acta: por lo que dice el equipo; si no, el sistema del acta."""
    texto = f"{equipo.equipo} {equipo.observaciones}"
    if _EQ_ALARMA.search(texto):
        return "alarma"
    if _EQ_CCTV.search(texto):
        return "CCTV"
    if acta.sistema:
        return acta.get_sistema_display_corto() if acta.sistema in ("CCTV", "GPS") else acta.get_sistema_display_corto().lower()
    return "seguridad electrónica"


def equipos_por_sistema(actas, clases=None):
    """{sistema: [(acta, equipo)]} en el orden en que aparecen los sistemas (las actas ya vienen por fecha)."""
    grupos = {}
    for a in actas:
        for e in a.equipos.all():
            if clases is None or e.clase in clases:
                grupos.setdefault(sistema_de(a, e), []).append((a, e))
    return grupos


def oraciones(texto):
    """Parte un párrafo del acta en oraciones (los técnicos escriben «…afectadas A petición del área…» sin punto).
    Un trozo corto («Según directivos») se une al siguiente; uno que sigue la idea («De carácter urgente…»), al anterior."""
    import re as _re
    t = " ".join((texto or "").split())
    if not t:
        return []
    piezas = [p.strip(" ,;") for p in _re.split(r"(?<=[.;])\s+|\s+(?=" + _INICIOS + ")", t) if p.strip(" ,;")]
    unidas = []
    pendiente = ""
    for p in piezas:
        if pendiente:
            p = f"{pendiente}, {p[:1].lower()}{p[1:]}"
            pendiente = ""
        if len(p.split()) <= 2 and not p.endswith("."):
            pendiente = p
            continue
        if unidas and (p[:1].islower() or _re.match(r"(De carácter|Para |Con |En las |En el )", p)):
            unidas[-1] = unidas[-1].rstrip(".") + " " + p[:1].lower() + p[1:]
        else:
            unidas.append(p)
    if pendiente:
        unidas.append(pendiente)
    return unidas


def _frase(texto):
    """Una línea del acta lista para el informe: errores comunes corregidos, mayúscula inicial y punto final."""
    import re as _re
    t = " ".join((texto or "").split())
    for patron, cambio in _CORRECCIONES:
        t = _re.sub(patron, cambio, t, flags=_re.I)
    t = t.rstrip(" ,;")
    if t and not t.endswith((".", ":", ";")):
        t += "."
    return t[:1].upper() + t[1:]


def _sistemas(actas):
    """Los sistemas intervenidos en las actas, en palabras (CCTV y GPS en mayúscula, los demás en minúscula).
    23/12/2026: si el acta dice CCTV pero el diagnóstico o los equipos hablan también de la alarma, se nombran ambos."""
    nombres = list(dict.fromkeys(a.get_sistema_display_corto() if a.sistema in ("CCTV", "GPS")
                                 else a.get_sistema_display_corto().lower() for a in actas if a.sistema))
    texto = " ".join(f"{a.diagnostico} {a.observaciones} " + " ".join(f"{e.equipo} {e.observaciones}" for e in a.equipos.all())
                     for a in actas).lower()
    for palabra, nombre in (("alarma", "alarma"), ("cctv", "CCTV"), ("cámara", "CCTV"), ("camara", "CCTV")):
        if palabra in texto and not any(nombre.lower() in n.lower() for n in nombres):
            nombres.append(nombre)
    return _y(nombres)


def _trabajos(actas, articulo=True):
    """Los trabajos hechos en las actas, en palabras: «el desmonte y la instalación». Sin artículo sirve de título.

    Una actividad escrita a mano en actas anteriores se nombra «el servicio de …»; si no hay ninguna, «la visita técnica».
    """
    nombres = [TRABAJOS.get(x.strip().lower(), f"el servicio de {x.strip().lower()}")
               for a in actas for x in a.actividad.split(",") if x.strip()] or ["la visita técnica"]
    if not articulo:
        nombres = [n.split(" ", 1)[1] for n in nombres]
    return _y(nombres)


def _de(trabajo):
    """«de» + el trabajo, con la contracción del español: «del desmonte», «de la instalación»."""
    return "del " + trabajo[3:] if trabajo.startswith("el ") else "de " + trabajo


def _minuscula(texto):
    """«Panel de alarma» → «panel de alarma», pero respeta siglas: «NVR», «GPRS»."""
    return texto[:1].lower() + texto[1:] if texto[1:2].islower() else texto


def _n(cantidad, singular, plural):
    """Cantidad con el sustantivo en singular o plural: «1 cámara», «3 cámaras»."""
    return f"{cantidad} {singular if cantidad == 1 else plural}"


def _lista_equipos(equipos):
    """Los equipos en una línea con su cantidad (hasta 15; si hay más, termina en «…»)."""
    return ", ".join(_minuscula(_frase(e.equipo).rstrip(".")) + (f" ({e.cantidad})" if e.cantidad and e.cantidad not in ("1", "01") else "")
                     for e in equipos[:15]) + ("…" if len(equipos) > 15 else "")


def textos(ticket):
    """Los textos del borrador (asunto, introducción, actividades, justificación, conclusiones)."""
    actas = actas_del_ticket(ticket)
    a0 = actas[0]
    sede = a0.lugar or (str(ticket.sede) if ticket.sede else "")
    ciudad = (a0.ciudad or (ticket.sede.ciudad if ticket.sede else "")).strip()
    sistemas = _sistemas(actas) or "seguridad electrónica"
    trabajo = _trabajos(actas)
    fechas = _y([_fecha_larga(timezone.localtime(a.fecha)) for a in actas])
    equipos = [e for a in actas for e in a.equipos.all()]
    retirados = [e for e in equipos if e.clase == EquipoActa.Clase.RETIRADO]
    intervenidos = [e for e in equipos if e.clase == EquipoActa.Clase.INTERVENIDO]
    utilizados = [e for e in equipos if e.clase == EquipoActa.Clase.UTILIZADO]
    hay_fotos = any(e.fotos.all() for e in equipos) or any(a.evidencias.exists() for a in actas)

    documenta = ["las actividades realizadas"]
    if retirados:
        documenta.append("el inventario de los equipos retirados (referencias, marcas y cantidades)")
    elif intervenidos or utilizados:
        documenta.append("la relación de los equipos intervenidos e instalados")
    if hay_fotos:
        documenta.append("las evidencias fotográficas de la intervención")
    introduccion = (f"En atención a la solicitud {ticket.radicado} ({ticket.asunto}), el día {fechas} se realizó {trabajo} "
                    f"del sistema de {sistemas} en la sede {sede} de {ticket.empresa}" + (f", en {ciudad}" if ciudad else "")).rstrip(".")
    introduccion += f". El presente informe documenta {_y(documenta)}."

    actividades = []
    # 24/12/2026: agrupado por sistema aunque vengan de varias actas (CCTV por un lado, alarma por otro)
    for sistema, pares in equipos_por_sistema(actas).items():
        for clase, frase in ((EquipoActa.Clase.RETIRADO, "Desmonte y recopilación de los componentes"),
                             (EquipoActa.Clase.INTERVENIDO, "Revisión e intervención de los equipos"),
                             (EquipoActa.Clase.UTILIZADO, "Suministro e instalación de materiales y repuestos")):
            lista = [e for _, e in pares if e.clase == clase]
            if lista:
                actividades.append(f"{frase} del sistema de {sistema}: {_lista_equipos(lista)}.")
    # Lo que el técnico escribió como hecho en las observaciones del resultado también es actividad realizada
    hechos, pedidos = [], []
    for a in actas:
        for linea in InformeBorrador.lineas(a.observaciones):
            for o in oraciones(linea):
                if _REQUIERE.search(o):
                    pedidos.append(_frase(o))
                elif _HECHO.search(o.strip()) or o.lower().startswith(("según", "configuraci", "instalaci", "mantenimiento")):
                    # el acta habla en presente («Se realiza…»); el informe cuenta lo que se hizo
                    hechos.append(__import__("re").sub(r"\b([Ss]e) realiza\b", r"\1 realizó", _frase(o)))
                else:
                    pedidos.append(_frase(o))
    actividades += list(dict.fromkeys(hechos))
    if any(e.referencia or e.serial or e.placa for e in equipos):
        actividades.append("Registro de los equipos con las referencias, seriales y números de inventario visibles en sus etiquetas.")
    if hay_fotos:
        actividades.append("Registro de evidencias fotográficas de los equipos.")

    if retirados:
        justificacion = (f"El registro {_de(trabajo)} y del inventario permite dejar constancia de los elementos recuperados del "
                         f"sistema de {sistemas} de la sede {sede}, apoyar su trazabilidad y facilitar los procesos "
                         "administrativos de control, almacenamiento o traslado de activos.")
    else:
        justificacion = (f"La intervención permite mantener en funcionamiento el sistema de {sistemas} de la sede {sede} y "
                         "deja constancia técnica del estado de los equipos y de los trabajos realizados.")
    if hay_fotos:
        justificacion += " Las fotografías incorporadas como anexo sirven de soporte visual de los equipos documentados."

    resultados = {ActaSoporte.Resultado.SOLUCIONADO: "quedó solucionada", ActaSoporte.Resultado.PARCIAL:
                  "quedó solucionada parcialmente", ActaSoporte.Resultado.RECOMENDACIONES: "quedó atendida con recomendaciones"}
    resultado = next((resultados[a.resultado] for a in reversed(actas) if a.resultado in resultados), "fue atendida")
    conclusiones = [f"Se realizó {trabajo} del sistema de {sistemas} de la sede {sede}" + (f", en {ciudad}" if ciudad else "") +
                    f"; la solicitud {resultado}."]
    if retirados:
        con_placa = [f"{e.equipo} {e.referencia}".strip() + f", inventario {e.placa or e.serial}" for e in retirados
                     if e.placa or e.serial]
        conclusiones.append(f"Se inventariaron {_n(len(retirados), 'equipo retirado', 'equipos retirados')} con sus referencias y marcas" +
                            (f" y, cuando estuvo visible, su número de inventario ({'; '.join(con_placa[:4])})" if con_placa else "") + ".")
        del_cliente = [e for e in retirados if e.propiedad == EquipoActa.Propiedad.CLIENTE]
        de_janotec = [e for e in retirados if e.propiedad == EquipoActa.Propiedad.JANOTEC]
        if del_cliente and len(del_cliente) == len(retirados):
            conclusiones.append("Los equipos retirados son del cliente y se le entregan.")
        elif del_cliente:
            conclusiones.append(f"{_n(len(del_cliente), 'equipo es', 'equipos son')} del cliente y se le entregan.")
        if de_janotec:
            conclusiones.append(f"{_n(len(de_janotec), 'equipo es', 'equipos son')} de JANOTEC (alquiler) y regresan a la bodega.")
    for sistema, pares in equipos_por_sistema(actas, (EquipoActa.Clase.INTERVENIDO, EquipoActa.Clase.UTILIZADO)).items():
        revisados = sum(1 for _, e in pares if e.clase == EquipoActa.Clase.INTERVENIDO)
        puestos = sum(1 for _, e in pares if e.clase == EquipoActa.Clase.UTILIZADO)
        partes = [p for p in (_n(revisados, "equipo revisado e intervenido", "equipos revisados e intervenidos") if revisados else "",
                              _n(puestos, "elemento instalado o reemplazado", "elementos instalados o reemplazados") if puestos else "") if p]
        if len(equipos_por_sistema(actas)) > 1 and partes:
            conclusiones.append(f"Sistema de {sistema}: {_y(partes)}; queda en funcionamiento.")
    hallazgos = [f"{_frase(e.equipo).rstrip('.')}: {_minuscula(_frase(e.observaciones))}" for e in intervenidos
                 if __import__("re").search(r"fallo|falla|dañ|sin grabaci|no tiene", e.observaciones, __import__("re").I)]
    if hallazgos:
        conclusiones.append("Hallazgos registrados durante la visita: " + " ".join(hallazgos))
    if pedidos:
        conclusiones.append("Quedan requerimientos pendientes del cliente, descritos en las recomendaciones.")
    if hay_fotos:
        conclusiones.append("Se realizó el registro fotográfico de la actividad como soporte técnico de la intervención efectuada.")
    # Lo que el cliente pidió o queda pendiente va primero en las recomendaciones (lo urgente, marcado)
    propias = [("Prioritario: " + p[:1].lower() + p[1:]) if "urgente" in p.lower() else p for p in dict.fromkeys(pedidos)]
    recomendaciones = propias + [f"Realizar mantenimiento preventivo del sistema de {sistemas} cada seis meses para conservar su "
                       "funcionamiento y detectar fallas a tiempo."]
    texto_equipos = " ".join(f"{e.equipo} {e.observaciones}" for e in equipos).lower()
    if any(p in texto_equipos for p in ("batería", "bateria", "pila")):
        recomendaciones.append("Verificar periódicamente el nivel de carga de las baterías del sistema y de las pilas de los "
                               "sensores, y reemplazarlas al terminar su vida útil.")
    if "disco" in texto_equipos and any(p in texto_equipos for p in ("fallo", "falla", "sectores", "dañ")) \
            and not any("disco" in p.lower() for p in propias):
        recomendaciones.insert(len(propias), "Reemplazar el disco duro del grabador y verificar que quede grabando: sin él no "
                                             "hay registro de video para consultar ante un evento.")
    if any(p in texto_equipos for p in ("balun", "adaptador", "fuente", "cable", "utp")):
        recomendaciones.append("Proteger el cableado, los balun y los adaptadores de voltaje de la humedad y de golpes, y "
                               "contar con protección eléctrica (UPS o regulador) para los equipos.")
    recomendaciones.append("Informar a JANOTEC cualquier novedad en el sistema para su verificación oportuna.")

    return {
        "destinatario": str(ticket.empresa),
        "asunto": f"{_trabajos(actas, articulo=False).capitalize()} del sistema de {sistemas} · sede {sede}",
        "introduccion": introduccion,
        "actividades": "\n".join(actividades),
        "justificacion": justificacion,
        "conclusiones": "\n".join(conclusiones),
        "recomendaciones": "\n".join(recomendaciones),
    }


# Va en las conclusiones cuando el informe propone equipos, materiales o servicios
ALCANCE = ("Se propone el suministro e instalación de los equipos, materiales y servicios relacionados en la tabla de equipos "
           "y materiales requeridos. El alcance comprende únicamente lo relacionado en ella; cualquier trabajo adicional se "
           "cotiza por aparte.")

GARANTIA = ("Vida útil: la vida útil de los equipos es de un (1) año, contado a partir de la fecha de entrega a satisfacción. "
            "JANOTEC S.A.S. reemplazará a sus expensas los equipos, materiales o partes que resulten de mala calidad o con "
            "defecto de fabricación durante el periodo de garantía; si el equipo no puede ser reparado, será restituido por "
            "uno nuevo de las mismas características del inicialmente entregado.")


def es_instalacion(ticket):
    """¿El ticket es una instalación? Solo las instalaciones llevan informe de entrega del proyecto."""
    from .models import Ticket

    if ticket.tipo == Ticket.Tipo.INSTALACION or (ticket.categoria_id and ticket.categoria.nombre.startswith("Instalación")):
        return True
    # La actividad del acta es una lista «Soporte , Instalación»; «Desinstalación» no cuenta
    return any(x.strip().lower() == "instalación" for a in ticket.actas.all() for x in a.actividad.split(","))


def tipo_sugerido(ticket):
    """Estudio si es un levantamiento para la propuesta; entrega del proyecto si es una instalación; si no, visita."""
    from .models import Ticket

    ficha = getattr(ticket, "ficha", None)
    if ticket.actas.exists() and es_instalacion(ticket) and not (ficha is not None and ficha.etapa == "levantamiento"):
        return InformeBorrador.Tipo.ENTREGA
    if ficha is not None and ficha.etapa == "levantamiento":
        return InformeBorrador.Tipo.ESTUDIO
    if ticket.tipo == Ticket.Tipo.REQUERIMIENTO and not (ficha and ficha.versiones.exists()):
        return InformeBorrador.Tipo.ESTUDIO
    return InformeBorrador.Tipo.VISITA


def _sistema_ticket(ticket, actas):
    """El sistema del informe: el de las actas o, si no, el del ticket; por defecto «seguridad electrónica»."""
    return _sistemas(actas) or (ticket.sistema_display if hasattr(ticket, "sistema_display") else "") or "seguridad electrónica"


def textos_estudio(ticket):
    """Informe de requerimientos técnicos (como los de Llanogas La Primavera o Ganacampo): zonas con la visual de cada
    punto, equipos a suministrar, justificación y garantía. Es la base de la propuesta económica."""
    actas = actas_del_ticket(ticket)
    sistema = _sistema_ticket(ticket, actas)
    sistema_txt = sistema if sistema[:2].isupper() else _minuscula(sistema)
    a0 = actas[0] if actas else None
    sede = (a0.lugar if a0 else "") or (str(ticket.sede) if ticket.sede else "")
    ciudad = ((a0.ciudad if a0 else "") or (ticket.sede.ciudad if ticket.sede else "")).strip()
    lugar = " · ".join(x for x in (sede, ciudad) if x)
    introduccion = (f"En atención a la solicitud {ticket.radicado} ({ticket.asunto}), me permito enviar el informe de requerimientos técnicos "
                    f"realizado por el personal técnico de JANOTEC S.A.S. en las instalaciones de {ticket.empresa}"
                    + (f" ({lugar})" if lugar else "")).rstrip(".")
    introduccion += (". En él se relacionan las zonas a cubrir, con la visual de cada punto, y los equipos y materiales "
                     "necesarios, que son la base de la propuesta económica.")
    actividades = [f"Estudio del sistema de {sistema_txt} en sitio."]
    for a in actas:
        actividades += InformeBorrador.lineas(a.diagnostico)
    actividades += ["Levantamiento de las zonas a cubrir, con registro fotográfico de la visual de cada punto.",
                    "Relación de los equipos y materiales necesarios para la solución."]
    ficha = getattr(ticket, "ficha", None)
    previo = getattr(ficha, "informe", None) if ficha else None
    recomendaciones = ["Informar de cualquier novedad presentada en el sistema para su verificación.",
                       f"Realizar mantenimiento preventivo del sistema de {sistema_txt} cada seis meses."]
    recomendaciones += [l for a in actas for l in InformeBorrador.lineas(a.observaciones)]
    return {
        "destinatario": str(ticket.empresa),
        "asunto": f"Requerimientos técnicos para el sistema de {sistema_txt}" + (f" · {sede}" if sede else ""),
        "introduccion": introduccion,
        "actividades": "\n".join(actividades),
        "justificacion": (f"Los requerimientos se definieron a partir de lo observado en sitio: las zonas a cubrir, las "
                          f"distancias y las condiciones de la instalación. Los equipos y materiales relacionados permiten "
                          f"implementar el sistema de {sistema_txt} con la cobertura requerida por {ticket.empresa}."),
        "conclusiones": "\n".join([
            "Con la visita se definieron las zonas a cubrir y la ubicación de cada equipo.",
            ALCANCE,
            "Los equipos, materiales y servicios relacionados son la base de la propuesta económica que enviará el área comercial."]),
        "recomendaciones": "\n".join(recomendaciones),
        "garantia": GARANTIA,
        "suministros": previo.materiales if previo else "",
        "servicios": previo.servicios if previo else "",
    }


def instalados(ticket):
    """Lo que quedó instalado, en líneas de la tabla («cantidad descripción | referencia | marca»): lo usado de la
    propuesta en el acta y, si no hay propuesta, los materiales y equipos utilizados del acta."""
    from .models import MaterialPropuestaActa

    lineas = []
    for m in MaterialPropuestaActa.objects.filter(acta__ticket=ticket, usado__gt=0).order_by("acta__fecha", "pk"):
        linea = f"{m.usado.normalize():f} {m.descripcion}"
        if m.referencia or m.marca:
            linea += f" | {m.referencia} | {m.marca}"
        lineas.append(linea)
    if lineas:
        return lineas
    for a in actas_del_ticket(ticket):
        for e in a.equipos.all():
            if e.clase == EquipoActa.Clase.UTILIZADO and e.equipo.strip():
                linea = f"{(e.cantidad or '1').strip()} {e.equipo.strip()}"
                if e.referencia or e.marca:
                    linea += f" | {e.referencia.strip()} | {e.marca.strip()}"
                lineas.append(linea)
    return lineas


def textos_entrega(ticket):
    """Informe de entrega del proyecto (solo instalaciones): lo que se instaló, cómo quedó y la garantía. Es el que se
    le envía al cliente con la entrega."""
    datos = textos(ticket)
    ficha = getattr(ticket, "ficha", None)
    version = ficha.versiones.filter(estado="aprobada").exclude(codigo="").order_by("-numero").first() if ficha else None
    propuesta = version.codigo.rsplit("-V", 1)[0] if version else ""
    actas = actas_del_ticket(ticket)
    a0 = actas[0]
    sede = a0.lugar or (str(ticket.sede) if ticket.sede else "")
    sistemas = _sistemas(actas) or "seguridad electrónica"
    fechas = _y([_fecha_larga(timezone.localtime(a.fecha)) for a in actas])
    datos["asunto"] = f"Entrega del proyecto: instalación del sistema de {sistemas} · sede {sede}"
    datos["introduccion"] = (
        f"En atención a la solicitud {ticket.radicado}" + (f" y a la propuesta {propuesta} aprobada" if propuesta else "")
        + f", JANOTEC S.A.S. hace entrega del proyecto de instalación del sistema de {sistemas} en la sede {sede} de "
        f"{ticket.empresa}, ejecutado el {fechas}. El presente informe documenta las actividades realizadas, los equipos y "
        "materiales instalados y las evidencias fotográficas de la entrega.")
    datos["conclusiones"] = "\n".join([
        f"Se entrega el sistema de {sistemas} instalado, configurado y en funcionamiento.",
        "Los equipos y materiales instalados son los relacionados en la tabla de este informe.",
        "Se realizó el registro fotográfico de la instalación como soporte de la entrega.",
        *[_frase(l) for a in actas for l in InformeBorrador.lineas(a.observaciones) if _HECHO.search(l.strip())]])
    datos["recomendaciones"] = "\n".join(["Informar de cualquier novedad presentada en el sistema para su verificación.",
                                         f"Realizar mantenimiento preventivo del sistema de {sistemas} cada seis meses.",
                                         *[_frase(l) for a in actas for l in InformeBorrador.lineas(a.observaciones)
                                           if not _HECHO.search(l.strip())]])
    datos["garantia"] = GARANTIA
    datos["suministros"] = "\n".join(instalados(ticket))
    datos["justificacion"] = ""
    return datos


def _zonas_desde_actas(borrador):
    """Cada equipo del acta con fotos se vuelve una zona del estudio (el técnico la renombra si hace falta)."""
    from .models import FotoZona, ZonaInforme

    n = 0
    for a in actas_del_ticket(borrador.ticket):
        for e in a.equipos.all():
            fotos = list(e.fotos.all())
            if not fotos:
                continue
            n += 1
            zona = ZonaInforme.objects.create(borrador=borrador, orden=n, nombre=e.equipo[:150], descripcion=e.observaciones)
            for f in fotos:
                FotoZona.objects.create(zona=zona, archivo=f.archivo.name, nombre_original=f.nombre_original)


def requeridos_de_actas(ticket):
    """Los equipos y materiales «requeridos» de las actas del ticket, como líneas de la tabla del informe.

    Formato de cada línea: «cantidad equipo | referencia | marca» (lo que lee InformeBorrador._fila).
    """
    lineas = []
    for a in actas_del_ticket(ticket):
        for e in a.equipos.all():
            if e.clase != EquipoActa.Clase.REQUERIDO or not e.equipo.strip():
                continue
            linea = f"{(e.cantidad or '1').strip()} {e.equipo.strip()}"
            if e.referencia or e.marca:
                linea += f" | {e.referencia.strip()} | {e.marca.strip()}"
            lineas.append(linea)
    return lineas


def generar(ticket, autor, borrador=None, tipo=None):
    """Crea (o vuelve a redactar) el borrador. El de visita exige acta; el de estudio no.

    Al volver a redactar se reemplaza el texto, pero se conservan las zonas, fotos, equipos y servicios ya escritos.
    """
    tipo = tipo or (borrador.tipo if borrador else tipo_sugerido(ticket))
    entrega = tipo == InformeBorrador.Tipo.ENTREGA
    datos = (textos_estudio(ticket) if tipo == InformeBorrador.Tipo.ESTUDIO
             else textos_entrega(ticket) if entrega else textos(ticket))
    # Lo que el técnico anotó como «requerido» en el acta llena la tabla de equipos y materiales requeridos
    if not datos.get("suministros") and not entrega:
        datos["suministros"] = "\n".join(requeridos_de_actas(ticket))
    # Un informe con equipos o servicios requeridos también dice qué se propone y su alcance
    con_requeridos = datos["suministros"].strip() or (borrador is not None and (borrador.suministros.strip()
                                                                                or borrador.servicios.strip()))
    if con_requeridos and not entrega and ALCANCE not in datos["conclusiones"]:
        datos["conclusiones"] += "\n" + ALCANCE
    if borrador is None:
        borrador = InformeBorrador.objects.create(ticket=ticket, creado_por=autor, tipo=tipo, **datos)
    else:
        cambia_tipo = borrador.tipo != tipo  # al pasar a (o desde) la entrega la tabla cambia de sentido
        for campo, valor in datos.items():
            if campo in ("suministros", "servicios") and getattr(borrador, campo).strip() and not cambia_tipo:
                continue
            setattr(borrador, campo, valor)
        borrador.tipo = tipo
        borrador.estado = InformeBorrador.Estado.BORRADOR
        borrador.save()
    if tipo == InformeBorrador.Tipo.ESTUDIO and not borrador.zonas.exists():
        _zonas_desde_actas(borrador)
    return borrador


def copia_pdf(borrador):
    """El PDF aprobado como archivo nuevo para adjuntarlo al ticket."""
    with borrador.archivo.open("rb") as f:
        return ContentFile(f.read(), name=f"Informe_tecnico_{borrador.ticket.radicado}.pdf")


def vigente(ticket):
    """El borrador de informe más reciente del ticket (o None si no tiene)."""
    return ticket.informes_borrador.select_related("aprobado_por", "creado_por").first()


def copiar_para_corregir(original, autor):
    from .models import FotoZona, ImagenEquipoInforme, Seguimiento, ZonaInforme

    campos = ("tipo", "destinatario", "asunto", "introduccion", "actividades", "justificacion",
              "conclusiones", "recomendaciones", "suministros", "servicios", "garantia")
    copia = InformeBorrador.objects.create(
        ticket=original.ticket, creado_por=autor, correccion_de=original,
        **{campo: getattr(original, campo) for campo in campos},
    )
    for zona in original.zonas.prefetch_related("fotos"):
        nueva = ZonaInforme.objects.create(borrador=copia, orden=zona.orden, nombre=zona.nombre,
                                          descripcion=zona.descripcion)
        FotoZona.objects.bulk_create([FotoZona(zona=nueva, archivo=f.archivo.name, nombre_original=f.nombre_original)
                                      for f in zona.fotos.all()])
    ImagenEquipoInforme.objects.bulk_create([
        ImagenEquipoInforme(borrador=copia, descripcion=i.descripcion, archivo=i.archivo.name)
        for i in original.imagenes_equipos.all()
    ])
    Seguimiento.objects.create(ticket=original.ticket, autor=autor, tipo=Seguimiento.Tipo.NOTA_INTERNA,
                               interno=True, mensaje="Creó una versión corregida del informe técnico entregado.")
    return copia


# ----------------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------------
E_TEXTO = ParagraphStyle("texto", parent=E, fontSize=9.5, leading=13.5, alignment=TA_JUSTIFY)
E_PIE_FOTO = ParagraphStyle("pie_foto", parent=E, fontSize=7.5, leading=9.5, alignment=TA_CENTER, textColor=GRIS)
E_CENTRO = ParagraphStyle("centro_inf", parent=E, alignment=TA_CENTER)


def _foto(foto, ancho, alto_max=None):
    """La foto reducida (y enderezada según el celular) para que el PDF no pese demasiado."""
    return _imagen(foto.archivo, ancho, alto_max)


def _imagen(archivo, ancho, alto_max=None):
    """La imagen de un archivo guardado, reducida para el PDF y encajada en ancho × alto_max (sin deformarla);
    None si no se puede leer."""
    try:
        with archivo.open("rb") as f:
            img = ImageOps.exif_transpose(Image.open(f)).convert("RGB")
    except Exception:  # noqa: BLE001 — una foto dañada o HEIC no detiene el informe
        return None
    img.thumbnail((900, 900))
    salida = BytesIO()
    img.save(salida, "JPEG", quality=72)
    salida.seek(0)
    escala = min(ancho / img.width, (alto_max or ancho * 1.25) / img.height)
    return ImagenPDF(salida, width=img.width * escala, height=img.height * escala)


def _vinetas(texto):
    """Cada línea del texto como viñeta del PDF."""
    return [Paragraph(f"•&nbsp;&nbsp;{_esc(l)}", ParagraphStyle("vineta", parent=E_TEXTO, leftIndent=10, firstLineIndent=-8,
                                                                    spaceAfter=2)) for l in InformeBorrador.lineas(texto)]


def _barra(texto, ancho, fondo=VERDE):
    """Barra de color con el título de una sección del PDF."""
    barra = Table([[Paragraph(_esc(texto), E_SECCION)]], colWidths=[ancho])
    barra.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), fondo)]))
    return barra


def _sin_tildes(texto):
    """Minúsculas sin tildes ni espacios repetidos, para comparar descripciones."""
    import unicodedata

    texto = unicodedata.normalize("NFD", (texto or "").lower())
    return " ".join("".join(c for c in texto if unicodedata.category(c) != "Mn").split())


def imagenes_del_catalogo(descripciones):
    """{descripción: imagen} de los ítems del catálogo de precios que tienen imagen de referencia.

    Un ítem corresponde a una línea si su descripción es igual a la de la línea o está contenida en ella (o al revés);
    si varios corresponden, gana la descripción más larga, que es la más específica.
    """
    from comercial.models import ItemCatalogo

    con_imagen = [(_sin_tildes(i.descripcion), i.imagen) for i in ItemCatalogo.objects.exclude(imagen="")]
    salida = {}
    for d in descripciones:
        buscada = _sin_tildes(d)
        candidatos = [(len(desc), img) for desc, img in con_imagen if desc and (desc in buscada or buscada in desc)]
        if buscada and candidatos:
            salida[d] = max(candidatos, key=lambda c: c[0])[1]
    return salida


def imagenes_de_la_tabla(borrador, descripciones):
    """{descripción: imagen} para la tabla: la subida en el informe y, si no hay, la del catálogo de precios."""
    propias = {_sin_tildes(i.descripcion): i.archivo for i in borrador.imagenes_equipos.all()} if borrador else {}
    salida = imagenes_del_catalogo(descripciones)
    salida.update({d: propias[_sin_tildes(d)] for d in descripciones if _sin_tildes(d) in propias})
    return salida


def _tabla_equipos(titulo, filas, ancho, borrador=None):
    """Tabla de equipos con las columnas del formato de JANOTEC: NUM, CANT, DESCRIPCIÓN, REFERENCIA, MARCA e IMAGEN DE
    REFERENCIA. Cada fila es {cantidad, descripcion, referencia, marca}; la mano de obra («servicio») solo lleva la
    cantidad y la descripción."""
    imagenes = imagenes_de_la_tabla(borrador, [f["descripcion"] for f in filas if not f.get("servicio")])
    # Encabezado alineado a la izquierda y con estos nombres: así lo lee de vuelta lectura_informe.leer_pdf
    blanco = ParagraphStyle("cab_tabla", parent=E_ETIQUETA, textColor=colors.white, fontSize=8)
    cuerpo = [[Paragraph(x, blanco) for x in ("NUM", "CANT", "DESCRIPCIÓN", "REFERENCIA", "MARCA", "IMAGEN DE REFERENCIA")]]
    for i, f in enumerate(filas, 1):
        if f.get("servicio"):
            cuerpo.append([_p(i, E_CENTRO), _p("1", E_CENTRO), _p(f["descripcion"]), "", "", ""])
            continue
        imagen = _imagen(imagenes[f["descripcion"]], ancho * 0.16, 22 * mm) if f["descripcion"] in imagenes else None
        cuerpo.append([_p(i, E_CENTRO), _p(f["cantidad"] or "1", E_CENTRO), _p(f["descripcion"]), _p(f["referencia"] or "N/A"),
                       _p(f["marca"] or "N/A"), imagen or ""])
    tabla = Table(cuerpo, colWidths=[ancho * x for x in (0.06, 0.08, 0.36, 0.18, 0.14, 0.18)], repeatRows=1)
    tabla.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, BORDE), ("BACKGROUND", (0, 0), (-1, 0), OLIVA),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, TINTE_VERDE]),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (5, 1), (5, -1), "CENTER"),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return [_seccion(titulo, ancho), tabla]


def _seccion(titulo, ancho):
    """Título de sección como en la propuesta: barra oliva con el texto en blanco."""
    estilo = ParagraphStyle("sec_inf", parent=E_ETIQUETA, fontSize=9.5, leading=12, textColor=colors.white)
    barra = Table([[Paragraph(_esc(titulo), estilo)]], colWidths=[ancho])
    barra.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), OLIVA), ("LEFTPADDING", (0, 0), (-1, -1), 7),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    # Va pegada a lo que sigue (sin KeepTogether: anidado dentro del cierre forzaría un salto de página)
    barra.spaceBefore, barra.spaceAfter, barra.keepWithNext = 12, 5, True
    return barra


def _datos_informe(borrador, actas, ancho):
    """Cuadro con los datos del informe (cliente, sede, ciudad, fecha, ticket, actas…), como el de la propuesta."""
    t = borrador.ticket
    ciudad = next((a.ciudad for a in actas if a.ciudad), "") or (t.sede.ciudad if t.sede else "")
    fecha = timezone.localtime(borrador.aprobado_en or timezone.now())
    tecnicos = ", ".join(dict.fromkeys(a.tecnico_texto for a in actas if a.tecnico_texto)) or "—"
    numeros = ", ".join(f"N° {a.numero}" for a in actas) or "—"
    filas = [("Cliente", str(t.empresa), "NIT", t.empresa.nit or "—"),
             ("Sede", (actas[0].lugar if actas else "") or str(t.sede or "—"), "Ciudad", ciudad or "—"),
             ("Dirigido a", borrador.destinatario, "Fecha", _fecha_larga(fecha)),
             ("Ticket", t.radicado, "Acta(s)", numeros),
             ("Técnico(s)", tecnicos, "Sistema", _sistema_ticket(t, actas))]
    ficha = getattr(t, "ficha", None)
    if borrador.es_entrega and ficha:
        version = ficha.versiones.filter(estado="aprobada").exclude(codigo="").order_by("-numero").first()
        if version:
            filas.insert(1, ("Propuesta", version.codigo.rsplit("-V", 1)[0], "Aprobada",
                             _fecha_larga(timezone.localtime(version.respondida)) if version.respondida else "—"))
    cuerpo = [[_p(a, E_ETIQUETA), _p(b), _p(c, E_ETIQUETA), _p(d)] for a, b, c, d in filas]
    tabla = Table(cuerpo, colWidths=[ancho * x for x in (0.14, 0.38, 0.12, 0.36)])
    tabla.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, BORDE), ("BACKGROUND", (0, 0), (0, -1), TINTE_VERDE),
                               ("BACKGROUND", (2, 0), (2, -1), TINTE_VERDE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return tabla


def _relacion_equipos(actas, ancho):
    """23/12/2026: tabla de lo que se intervino, instaló o retiró en la visita (del acta), con lo que se le hizo a cada uno."""
    clases = {EquipoActa.Clase.INTERVENIDO: "Intervenido", EquipoActa.Clase.UTILIZADO: "Instalado",
              EquipoActa.Clase.RETIRADO: "Retirado"}
    # 24/12/2026: agrupados por sistema (CCTV, alarma…) aunque vengan de varias actas
    equipos = [e for pares in equipos_por_sistema(actas, tuple(clases)).values() for _, e in pares]
    if not equipos:
        return None
    blanco = ParagraphStyle("cab_rel", parent=E_ETIQUETA, textColor=colors.white, fontSize=8)
    cuerpo = [[Paragraph(x, blanco) for x in ("N°", "CANT", "EQUIPO O MATERIAL", "MARCA", "SERIAL / REF.", "ESTADO",
                                              "TRABAJO REALIZADO")]]
    for i, e in enumerate(equipos, 1):
        cuerpo.append([_p(i, E_CENTRO), _p(e.cantidad or "1", E_CENTRO), _p(_frase(e.equipo).rstrip(".")), _p(e.marca or "N/A"),
                       _p(e.serial or e.referencia or e.placa or "N/A"), _p(clases[e.clase], E_CENTRO),
                       _p(_frase(sin_credenciales(e.observaciones)) or "—")])
    tabla = Table(cuerpo, colWidths=[ancho * x for x in (0.05, 0.07, 0.19, 0.12, 0.13, 0.11, 0.33)], repeatRows=1)
    tabla.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, BORDE), ("BACKGROUND", (0, 0), (-1, 0), OLIVA),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, TINTE_VERDE]),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return tabla


def _anexo_por_equipo(grupos, ancho):
    """23/12/2026: el anexo ordenado por equipo: un subtítulo con el equipo (marca y serial) y debajo sus fotos, en
    marcos iguales de tres por fila; la numeración de las fotos sigue de un equipo al otro."""
    estilo = ParagraphStyle("grupo_foto", parent=E_ETIQUETA, fontSize=9, leading=12, textColor=OLIVA)
    partes, n = [], 0
    for titulo, celdas in grupos:
        # una tabla por fila: así las fotos siguen en la misma hoja y solo la fila que no cabe pasa a la siguiente
        filas = [t for t in (_anexo_fotos(celdas[i:i + 3], ancho, desde=n + i) for i in range(0, len(celdas), 3)) if t]
        if not filas:
            continue
        n += len(celdas)
        cabeza = Paragraph(_esc(titulo), estilo)
        cabeza.spaceBefore, cabeza.spaceAfter, cabeza.keepWithNext = 6, 3, True
        partes += [cabeza, *filas]
    return partes


def _anexo_fotos(celdas, ancho, desde=0):
    """Las fotos en una cuadrícula de tres, cada una en su marco del mismo tamaño y con «Foto N.» y su descripción."""
    col = ancho / 3
    alto = 52 * mm
    marcos = []
    for n, (foto, pie) in enumerate(celdas, 1):
        imagen = _foto(foto, col - 12, alto)
        if imagen is None:
            continue
        marco = Table([[imagen], [Paragraph(f"<b>Foto {desde + len(marcos) + 1}.</b> {_esc(pie[:150])}", E_PIE_FOTO)]],
                      colWidths=[col - 6], rowHeights=[alto + 6, None])
        marco.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, BORDE), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                   ("VALIGN", (0, 0), (0, 0), "MIDDLE"), ("BACKGROUND", (0, 1), (-1, 1), TINTE_VERDE),
                                   ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        marcos.append(marco)
    if not marcos:
        return None
    filas = [marcos[i:i + 3] + [""] * (3 - len(marcos[i:i + 3])) for i in range(0, len(marcos), 3)]
    tabla = Table(filas, colWidths=[col] * 3)
    tabla.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    return tabla


def firmante(borrador):
    """Quién firma el informe: el coordinador del área técnica.

    Si lo generó el coordinador, él; si no, el coordinador activo (el que tenga firma escaneada, de preferencia).
    """
    from accounts.models import Usuario

    autor = borrador.creado_por
    if autor and autor.coordina_tecnica:
        return autor
    coordinadores = Usuario.coordinadores().order_by("pk")
    return next((u for u in coordinadores if u.firma), None) or coordinadores.first() or autor


def _bloque_firma(usuario, ancho):
    """Firma centrada al final del informe.

    Si el coordinador subió su firma digital autorizada (campo «firma escaneada» de su usuario), va TAL CUAL:
    la imagen completa (firma, línea, nombre y cargo), centrada y sin agregarle texto. Si no la ha subido, se
    escribe en texto: espacio para firmar, la línea, el nombre y el cargo.
    """
    from comercial.pdf import _firma_usuario

    imagen = _firma_usuario(usuario, ancho * 0.5, 110)
    if imagen:
        imagen.hAlign = "CENTER"
        return imagen
    nombre = (usuario.get_full_name() or usuario.username) if usuario else "Coordinación del área técnica"
    cargo = (usuario.cargo if usuario else "") or "Coordinador TIC"
    centrado = ParagraphStyle("firma", parent=E_TEXTO, alignment=1, spaceBefore=0, spaceAfter=0, leading=13)
    filas = [[Spacer(1, 40)], ["_" * 40], [Paragraph(f"<b>{_esc(nombre)}</b>", centrado)],
             [Paragraph(_esc(cargo), centrado)], [Paragraph("JANOTEC S.A.S.", centrado)]]
    tabla = Table(filas, colWidths=[ancho * 0.6], hAlign="CENTER")
    tabla.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    return tabla


def pdf(borrador, definitivo=False):
    """(nombre, bytes) del informe con el membrete y la estética de la propuesta: título, cuadro de datos, secciones
    numeradas en barras oliva, tabla de equipos, fotos en marcos iguales y la firma junto al cierre.
    Sin ``definitivo`` lleva la marca de agua BORRADOR (en revisión de dirección ya sale en limpio)."""
    from django.conf import settings

    t = borrador.ticket
    actas = actas_del_ticket(t)
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=31 * mm,
                            bottomMargin=27 * mm, title=f"{borrador.titulo_documento.capitalize()} {t.radicado}",
                            author="JANOTEC S.A.S.")
    ancho = doc.width
    titulo = ParagraphStyle("titulo_doc", parent=E_ETIQUETA, fontSize=15, leading=19, alignment=TA_CENTER, textColor=OLIVA)
    subtitulo = ParagraphStyle("subtitulo_doc", parent=E, fontSize=9.5, leading=12.5, alignment=TA_CENTER, textColor=GRIS)
    h = [Paragraph(borrador.titulo_documento, titulo), Spacer(1, 3), Paragraph(_esc(borrador.asunto), subtitulo),
         Spacer(1, 10), _datos_informe(borrador, actas, ancho)]

    # Orden fijo de JANOTEC: introducción, actividades realizadas (lo que dice el acta), tabla de equipos y materiales
    # (requeridos, o instalados en la entrega), justificación, anexo fotográfico y conclusiones.
    n = 0

    def seccion(texto):
        nonlocal n
        n += 1
        return _seccion(f"{n}. {texto}", ancho)

    h += [seccion("INTRODUCCIÓN"), Paragraph(_esc(borrador.introduccion), E_TEXTO)]
    diagnostico = [] if borrador.es_estudio else [_frase(l) for a in actas for l in InformeBorrador.lineas(a.diagnostico)]
    if diagnostico:  # lo que se encontró, tal como quedó en el acta
        h += [seccion("DIAGNÓSTICO"), *_vinetas("\n".join(diagnostico))]
    h += [seccion("ACTIVIDADES REALIZADAS"), *_vinetas(borrador.actividades)]
    filas = borrador.filas_requeridas()
    relacion = None if (filas or borrador.es_estudio) else _relacion_equipos(actas, ancho)
    if relacion is not None:
        h += [seccion("RELACIÓN DE EQUIPOS Y MATERIALES"), relacion]
    if filas:
        nombre = "EQUIPOS Y MATERIALES INSTALADOS" if borrador.es_entrega else "EQUIPOS Y MATERIALES REQUERIDOS"
        n += 1
        h += _tabla_equipos(f"{n}. {nombre}", filas, ancho, borrador)
    if borrador.justificacion.strip():
        h += [seccion("JUSTIFICACIÓN"), Paragraph(_esc(borrador.justificacion), E_TEXTO)]

    # Anexo fotográfico: la visual de cada zona y lo registrado en el acta (equipos y evidencias del trabajo)
    celdas = []
    for z in borrador.zonas.prefetch_related("fotos"):
        pie = z.nombre + (f": {z.descripcion.strip()}" if z.descripcion.strip() else "")
        celdas += [(foto, pie) for foto in z.fotos.all()]
    grupos = [("Zonas", celdas)] if celdas else []
    sueltas, hay_ubicacion = [], False
    if not borrador.es_estudio:  # en el estudio las fotos del acta ya son las zonas
        # 24/12/2026: por sistema aunque sean varias actas; las evidencias sueltas al final y la ubicación una sola vez
        for sistema, pares in equipos_por_sistema(actas).items():
            for _, e in pares:
                fotos = list(e.fotos.all())
                if fotos:
                    nombre = _frase(e.equipo).rstrip(".")
                    titulo = f"{len(grupos) + 1}. {nombre}" + "".join(f" · {x}" for x in (e.marca, e.serial and f"Serial {e.serial}") if x)
                    grupos.append((titulo, [(foto, nombre) for foto in fotos]))
        for a in actas:
            for ev in a.evidencias.all():
                if not ev.es_imagen:
                    continue
                if "ubicaci" in ev.nombre_original.lower():
                    if hay_ubicacion:
                        continue
                    hay_ubicacion = True
                    sueltas.append((ev, "Ubicación de la visita"))
                else:
                    sueltas.append((ev, ev.get_etapa_display()))
        if sueltas:
            grupos.append((f"{len(grupos) + 1}. Evidencias del trabajo", sueltas))
    anexo = (_anexo_por_equipo(grupos, ancho) if len(grupos) > 1 or (grupos and grupos[0][0] != "Zonas")
             else [t for t in [_anexo_fotos(celdas, ancho)] if t is not None])
    if anexo:
        h += [seccion("ANEXO DE EVIDENCIAS FOTOGRÁFICAS"), *anexo]

    # Cierre: conclusiones, recomendaciones y garantía; la última parte va junto a la firma para que no quede sola
    h += [seccion("CONCLUSIONES"), *_vinetas(borrador.conclusiones)]
    cierre = []
    if borrador.recomendaciones.strip():  # el título va con sus viñetas y la firma: no queda solo al pie de una hoja
        cierre = [seccion("RECOMENDACIONES"), *_vinetas(borrador.recomendaciones)]
    if borrador.garantia.strip():
        h += cierre
        cierre = [seccion("GARANTÍA Y VIDA ÚTIL"), Paragraph(_esc(borrador.garantia), E_TEXTO)]
    if borrador.es_entrega:
        recibio = next((a for a in reversed(actas) if a.recibio), None)
        if recibio:
            cierre += [Spacer(1, 6), Paragraph(
                f"La entrega quedó firmada a satisfacción por <b>{_esc(recibio.recibio)}</b>"
                + (f" ({_esc(recibio.cargo_recibio)})" if recibio.cargo_recibio else "")
                + f" en el acta de soporte N° {recibio.numero}.", E_TEXTO)]
    # Firma: la del coordinador del área técnica (su firma escaneada o la línea con nombre y cargo).
    # La aprobación de dirección queda registrada en la plataforma (quién y cuándo), no en el documento.
    h.append(KeepTogether(cierre + [Spacer(1, 10), Paragraph("Cordialmente,", E_TEXTO), Spacer(1, 4),
                                    _bloque_firma(firmante(borrador), ancho)]))

    marca = settings.BASE_DIR / "static" / "img" / "marca"

    def pagina(canvas, documento):
        """El membrete de JANOTEC en cada hoja (como la propuesta), el número de página y, mientras no esté aprobado,
        la marca de agua «BORRADOR»."""
        canvas.saveState()
        canvas.drawImage(str(marca / "membrete-inferior.jpg"), 1.5, -9.84, width=609.9, height=540.84)
        canvas.drawImage(str(marca / "membrete-superior.jpg"), -0.55, 651.7, width=612.55, height=150.75)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(GRIS)
        canvas.drawRightString(letter[0] - 28 * mm, letter[1] - 27 * mm, f"{t.radicado} · Página {documento.page}")
        if not definitivo:
            canvas.setFont("Helvetica-Bold", 90)
            canvas.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.12))
            canvas.translate(letter[0] / 2, letter[1] / 2)
            canvas.rotate(45)
            canvas.drawCentredString(0, -30, "BORRADOR")
        canvas.restoreState()

    doc.build(h, onFirstPage=pagina, onLaterPages=pagina)
    sufijo = "" if definitivo else "_BORRADOR"
    base = "Informe_de_entrega" if borrador.es_entrega else "Informe_tecnico"
    return f"{base}_{t.radicado}{sufijo}.pdf", buf.getvalue()


def enviar_a_direccion(borrador, usuario, *, notificar=True):
    """Coordinación da el informe por revisado y lo envía a dirección, que lo aprueba o lo devuelve."""
    from . import notificaciones
    from .models import Seguimiento

    borrador.estado = InformeBorrador.Estado.REVISION
    borrador.listo_en = None
    borrador.save(update_fields=["estado", "listo_en", "actualizado"])
    Seguimiento.objects.create(ticket=borrador.ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                               mensaje="Envió el informe técnico a dirección para su revisión y aprobación.")
    if notificar:
        notificaciones.informe_para_aprobar(borrador, usuario)


def pasar_a_revision(borrador, usuario, *, notificar=True):
    """Quien redacta el informe (el encargado de los informes) lo deja listo para que el Coordinador TIC lo revise."""
    from . import notificaciones
    from .models import Seguimiento

    borrador.listo_en = timezone.now()
    borrador.listo_por = usuario
    borrador.save(update_fields=["listo_en", "listo_por", "actualizado"])
    Seguimiento.objects.create(ticket=borrador.ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                               mensaje="Terminó el informe técnico y lo pasó a revisión del Coordinador TIC.")
    if notificar:
        notificaciones.informe_para_revisar(borrador, usuario)


def devolver_al_autor(borrador, usuario, motivo, *, notificar=True):
    """El Coordinador TIC devuelve el informe a quien lo redactó con lo que hay que corregir."""
    from . import notificaciones
    from .models import Seguimiento

    autor = borrador.listo_por or borrador.creado_por
    borrador.listo_en = None
    borrador.save(update_fields=["listo_en", "actualizado"])
    Seguimiento.objects.create(ticket=borrador.ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                               mensaje=f"Devolvió el informe técnico a quien lo redactó para corregir: {motivo}")
    if notificar and autor:
        notificaciones.informe_devuelto_al_autor(borrador, usuario, autor, motivo)


def devolver(borrador, usuario, motivo, *, notificar=True):
    """Dirección devuelve el informe a coordinación con lo que hay que corregir; vuelve a borrador."""
    from . import notificaciones
    from .models import Seguimiento

    borrador.estado = InformeBorrador.Estado.BORRADOR
    borrador.save(update_fields=["estado", "actualizado"])
    Seguimiento.objects.create(ticket=borrador.ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                               mensaje=f"Devolvió el informe técnico para corregir: {motivo}")
    if notificar:
        notificaciones.informe_revisado(borrador, usuario, aprobado=False, motivo=motivo)


def aprobar(borrador, usuario):
    """Pasa a limpio: PDF definitivo guardado y el borrador queda aprobado."""
    borrador.estado = InformeBorrador.Estado.APROBADO
    borrador.listo_en = None
    borrador.aprobado_por = usuario
    borrador.aprobado_en = timezone.now()
    nombre, contenido = pdf(borrador, definitivo=True)
    borrador.archivo.save(nombre, ContentFile(contenido), save=False)
    borrador.save()
    return borrador
