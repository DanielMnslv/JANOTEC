"""Paso a paso del área técnica en cada ticket.

Como el acta sin ticket (primero el cliente, luego la sede), el ticket avanza un paso a la vez: el siguiente se
habilita cuando el anterior está completo. Coordinación puede omitir un paso dejando el motivo (queda en el historial).
"""
from django.db.models import Q
from django.utils import timezone

from .models import PasoSaltado, Ticket

E = Ticket.Estado
# (clave, nombre, lo que hay que hacer, quién lo hace, se habilita cuando…)
PASOS = [
    ("recepcion", "Recepcionar", "Revisar los datos de la solicitud y marcarla como recepcionada.", "Coordinación", ""),
    ("asignacion", "Asignar técnico", "Elegir el técnico encargado.", "Coordinación", "esté recepcionado"),
    ("programacion", "Programar la visita", "Llevar el ticket al cronograma con fecha, hora y técnicos.", "Coordinación",
     "tenga técnico asignado"),
    ("visita", "Visita y acta", "Ir al sitio y diligenciar el acta de soporte al terminar.", "Técnico",
     "la visita esté programada"),
    ("informe", "Informe", "Generar el borrador del informe desde el acta; coordinación lo aprueba y se entrega.",
     "Técnico y coordinación", "esté el acta de la visita"),
    ("cierre", "Confirmación y cierre", "El cliente confirma que quedó bien; si no responde, se cierra solo.", "Cliente",
     "se haya entregado el trabajo"),
]
# Los que coordinación puede omitir (recepcionar y cerrar tienen su propio botón)
OMITIBLES = {"asignacion", "programacion", "visita", "informe"}
# Mientras está en otra área, el paso a paso técnico espera
EN_OTRA_AREA = {E.EN_PROCESO: "el área comercial", E.PROPUESTA_ENVIADA: "el área comercial", E.EN_INVENTARIO: "bodega"}
DESPUES_DE_LA_VISITA = {E.VISITA_EJECUTADA, E.INFORME, E.CERRADO}
# Cambios de estado que el flujo permite desde cada estado (lo demás se hace con «Omitir paso», con su motivo)
SIGUIENTES = {
    E.GENERADO: {E.RECEPCIONADO, E.EN_PROCESO, E.CANCELADO},
    E.RECEPCIONADO: {E.EN_CRONOGRAMA, E.EN_PROCESO, E.CANCELADO, E.GENERADO},
    E.EN_CRONOGRAMA: {E.AUTORIZADO, E.VISITA_EJECUTADA, E.INFORME, E.PENDIENTE_VISITA, E.RECEPCIONADO, E.CANCELADO},
    E.AUTORIZADO: {E.VISITA_EJECUTADA, E.INFORME, E.PENDIENTE_VISITA, E.RECEPCIONADO, E.CANCELADO},
    E.VISITA_EJECUTADA: {E.CERRADO, E.PENDIENTE_VISITA, E.INFORME},
    # 21/12/2026: con el acta de la visita parcial se puede hacer el informe antes de volver
    E.PENDIENTE_VISITA: {E.EN_CRONOGRAMA, E.INFORME, E.CERRADO, E.CANCELADO},
    E.INFORME: {E.VISITA_EJECUTADA, E.EN_PROCESO, E.CERRADO},
    E.EN_PROCESO: {E.PROPUESTA_ENVIADA, E.EN_INVENTARIO, E.RECEPCIONADO, E.GENERADO, E.CERRADO, E.CANCELADO},
    E.PROPUESTA_ENVIADA: {E.EN_PROCESO, E.EN_INVENTARIO, E.RECEPCIONADO, E.GENERADO, E.CERRADO, E.CANCELADO},
    E.EN_INVENTARIO: {E.RECEPCIONADO, E.EN_PROCESO, E.CANCELADO},
    # 16/12/2026: un ticket cerrado sin informe (p. ej. un desmonte) se reabre en «Informe en elaboración» para hacerlo
    E.CERRADO: {E.PENDIENTE_VISITA, E.INFORME},
    E.CANCELADO: set(),
}


def _hechos(ticket):
    """Qué pasos ya se cumplieron, según lo que de verdad tiene el ticket."""
    from . import etapas

    estado = ticket.estado
    actividades = ticket.actividades.exists() if ticket.pk else False
    nueva_visita = estado == E.PENDIENTE_VISITA  # hay que volver: se programa y se hace otra visita
    hecho = {
        "recepcion": estado != E.GENERADO,
        "asignacion": bool(ticket.asignado_a_id) or actividades,
        "programacion": not nueva_visita and (actividades or estado in (E.EN_CRONOGRAMA, E.AUTORIZADO) or estado in DESPUES_DE_LA_VISITA),
        "visita": not nueva_visita and estado in DESPUES_DE_LA_VISITA,
        "informe": estado == E.CERRADO or (estado == E.VISITA_EJECUTADA and ticket.adjuntos.filter(es_informe=True).exists()),
        "cierre": estado == E.CERRADO,
    }
    if nueva_visita and actividades and ticket.actividades.filter(
            Q(fecha__gte=timezone.localdate()) | Q(fecha_hasta__gte=timezone.localdate())).exists():
        hecho["programacion"] = True  # ya quedó programada la nueva visita
    return hecho, etapas.lleva_informe(ticket)


def calcular(ticket):
    """Los pasos del ticket con su situación: hecho, actual, omitido o por habilitar."""
    if ticket.area != Ticket.Area.TECNICA or ticket.estado == E.CANCELADO:
        return None
    hecho, lleva_informe = _hechos(ticket)
    ficha = getattr(ticket, "ficha", None)
    levantamiento = bool(ficha and ficha.etapa == "levantamiento")
    omitidos = {p.paso: p for p in (ticket.pasos_saltados.select_related("autor") if ticket.pk else [])}
    # Si ya se cumplió un paso posterior, los anteriores quedaron atrás (tickets que avanzaron antes de existir el paso a paso)
    orden = [p[0] for p in PASOS]
    for i, clave in enumerate(orden):
        if any(hecho[c] for c in orden[i + 1:]):
            hecho[clave] = True
    if not lleva_informe and not levantamiento:
        hecho["informe"] = True
    if ticket.estado in EN_OTRA_AREA:
        return {"pasos": [], "actual": None, "total": 0, "levantamiento": levantamiento, "nueva_visita": False,
                "otra_area": EN_OTRA_AREA[ticket.estado], "paso": None}
    pasos, actual = [], None
    for clave, nombre, hacer, quien, cuando in PASOS:
        if clave == "informe" and not (lleva_informe or levantamiento):
            continue
        if clave == "cierre" and levantamiento:
            nombre, hacer, quien = ("Pasar a Administrativo", "Enviar el informe del requerimiento y pasar el ticket al "
                                    "área Administrativa para la propuesta.", "Técnico")
            hecho["cierre"] = False
        omitido = omitidos.get(clave)
        listo = hecho[clave] or omitido is not None
        es_actual = not listo and actual is None
        if es_actual:
            actual = clave
        pasos.append({"clave": clave, "nombre": nombre, "hacer": hacer, "quien": quien, "cuando": cuando,
                      "hecho": hecho[clave], "omitido": omitido, "actual": es_actual,
                      "bloqueado": not listo and not es_actual, "omitible": clave in OMITIBLES})
    for i, p in enumerate(pasos, 1):
        p["numero"] = i
    otra_area = EN_OTRA_AREA.get(ticket.estado)
    # 21/12/2026: el acta ya se guardó pero sin marcar la visita como ejecutada: no se pide otra desde cero
    acta_sin_marcar = None
    if actual == "visita" and ticket.estado in (E.EN_CRONOGRAMA, E.AUTORIZADO) and not levantamiento:
        acta_sin_marcar = ticket.actas.order_by("-fecha", "-numero").first()
    return {"pasos": pasos, "actual": actual, "total": len(pasos), "levantamiento": levantamiento,
            "nueva_visita": ticket.estado == E.PENDIENTE_VISITA, "otra_area": otra_area,
            "paso": next((p for p in pasos if p["actual"]), None), "acta_sin_marcar": acta_sin_marcar}


def listo(ticket, clave):
    """¿Ya se cumplió (u omitió) el paso? Para habilitar lo que sigue."""
    info = calcular(ticket)
    if info is None:
        return True
    p = next((p for p in info["pasos"] if p["clave"] == clave), None)
    return p is None or p["hecho"] or p["omitido"] is not None


def puede_hacer_visita(ticket):
    """El acta se habilita cuando hay técnico y la visita está programada (o coordinación omitió esos pasos)."""
    return listo(ticket, "asignacion") and listo(ticket, "programacion")


def omitir(ticket, clave, motivo, autor):
    """Coordinación salta un paso del área técnica: queda registrado con su motivo y una nota interna en el historial."""
    from .models import Seguimiento

    nombre = dict((p[0], p[1]) for p in PASOS)[clave]
    PasoSaltado.objects.get_or_create(ticket=ticket, paso=clave, defaults={"motivo": motivo[:300], "autor": autor})
    Seguimiento.objects.create(ticket=ticket, autor=autor, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                               mensaje=f"Omitió el paso «{nombre}». Motivo: {motivo}")
    ticket.save(update_fields=["actualizado"])


# Botón de cada paso en las tablas («Siguiente paso»): ruta y texto
_BOTON = {
    "recepcion": ("recepcionar", "Recepcionar"),
    "asignacion": ("ticket_detalle", "Asignar técnico"),
    "programacion": ("cronograma:semana", "Programar"),
    "visita": ("acta_nueva", "Hacer el acta"),
    "informe": ("informe_borrador", "Hacer el informe"),
    "cierre": ("ticket_detalle", "Ver cierre"),
}


def siguiente(ticket, usuario):
    """Lo que sigue en el ticket, para la columna «Siguiente paso» de las tablas.

    Devuelve el nombre del paso, quién lo hace, «n de N» y, si le toca a quien mira, el enlace y el texto del botón.
    Si el ticket está en otra área (comercial o bodega) dice dónde está; si ya se cerró, devuelve None.
    """
    from django.urls import reverse

    if ticket.estado in Ticket.ESTADOS_FINALES:
        return None
    info = calcular(ticket)
    if info is None:
        return None
    if info["otra_area"]:
        return {"nombre": f"En {info['otra_area']}", "quien": "", "numero": 0, "total": 0, "url": "", "boton": "", "post": False}
    p = info["paso"]
    if p is None:
        return None
    quien = p["quien"]
    le_toca = (("Coordinación" in quien and usuario.es_supervisor)
               or ("Técnico" in quien and (usuario.es_supervisor or ticket.asignado_a_id == usuario.pk)))
    url, boton = "", ""
    if le_toca:
        ruta, boton = _BOTON[p["clave"]]
        if p["clave"] == "cierre" and info["levantamiento"]:
            boton = "Pasar a Administrativo"
        url = reverse(ruta) if ruta == "cronograma:semana" else reverse(ruta, args=[ticket.radicado])
    return {"nombre": p["nombre"], "quien": quien, "numero": p["numero"], "total": info["total"], "url": url, "boton": boton,
            "post": p["clave"] == "recepcion" and le_toca}
