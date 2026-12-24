"""Visitas no programadas (24/12/2026).

A veces el técnico atiende una sede «de paso», por estar cerca de otra visita del cronograma, y solo queda el acta de
SafetyTrack. Desde ese PDF se registra todo de una vez, con la fecha real de la visita:

1. el ticket (nuevo, o uno abierto que ya existía para esa sede),
2. la actividad en el cronograma, marcada como «no programada» (no pide autorización ni avisa a técnicos ni al cliente),
3. el acta completa (equipos, fotos, firmas; contraseñas e IP reservadas) con tickets.acta_safetytrack.crear,
4. el ticket queda en «Visita técnica ejecutada», listo para el informe.
"""
import re
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from tickets.acta_safetytrack import _llano, crear, leer, tecnico_de

from .models import Actividad

RELLENO = {"sa", "s", "a", "sas", "esp", "de", "del", "la", "las", "los", "el", "y", "e", "ltda", "s.a", "s.a.s", "cia"}


def _palabras(texto):
    return {p for p in re.findall(r"[a-z0-9]+", _llano(texto)) if p not in RELLENO and len(p) > 1}


def _parecido(a, b):
    pa, pb = _palabras(a), _palabras(b)
    if not pa or not pb:
        return 0
    comunes = len(pa & pb)
    # «CUSIANAGAS» contiene «cusiana»: también cuenta
    comunes += sum(1 for x in pa - pb for y in pb - pa if len(y) >= 5 and (y in x or x in y))
    return comunes


def empresa_probable(nombre):
    from accounts.models import Empresa

    mejor, puntos = None, 0
    for e in Empresa.objects.filter(activa=True):
        p = _parecido(nombre, e.razon_social)
        if p > puntos:
            mejor, puntos = e, p
    return mejor


def sede_probable(empresa, nombre, ciudad=""):
    if empresa is None:
        return None
    mejor, puntos = None, 0
    for s in empresa.sedes.filter(activa=True):
        p = _parecido(nombre, s.nombre) * 2 + (1 if ciudad and _parecido(ciudad, s.ciudad) else 0)
        if p > puntos:
            mejor, puntos = s, p
    return mejor


def categoria_probable(sistema, texto=""):
    from tickets.models import Categoria

    claves = {"cctv": ("cctv", "video", "camara"), "alarma": ("alarma", "intrus"), "acceso": ("acceso",),
              "incendio": ("incendio",), "fibra": ("fibra",), "radio": ("radio",), "solar": ("fotovolt", "solar"),
              "electric": ("electric", "ups", "respaldo"), "cableado": ("cableado", "red")}
    buscado = _llano(f"{sistema} {texto}")
    categorias = list(Categoria.objects.filter(activa=True).order_by("orden", "nombre"))
    for palabras in claves.values():
        if any(p in _llano(sistema) for p in palabras):
            for c in categorias:
                if any(p in _llano(c.nombre) for p in palabras):
                    return c
    for c in categorias:
        if _palabras(c.nombre) & _palabras(buscado):
            return c
    return categorias[0] if categorias else None


def tipos_probables(datos):
    """(tipo de ticket, tipo de actividad) según lo que dice el acta."""
    from tickets.models import Ticket

    texto = _llano(f"{datos['actividad']} {datos['diagnostico']}")
    if "requerimiento" in texto:
        return Ticket.Tipo.REQUERIMIENTO, Actividad.Tipo.VISITA
    if "instalac" in _llano(datos["actividad"]):
        return Ticket.Tipo.INSTALACION, Actividad.Tipo.INSTALACION
    if "mantenimiento" in _llano(datos["actividad"]):
        return Ticket.Tipo.MANTENIMIENTO, Actividad.Tipo.MANTENIMIENTO
    return Ticket.Tipo.SOPORTE, Actividad.Tipo.SOPORTE


def propuesta(archivo):
    """Lo que se propone registrar a partir del PDF (para mostrarlo y que coordinación lo confirme o corrija)."""
    from tickets.models import ActaSoporte, Ticket

    datos = leer(archivo)
    existente = ActaSoporte.objects.filter(numero=datos["numero"]).select_related("ticket").first()
    empresa = empresa_probable(datos["cliente"])
    sede = sede_probable(empresa, datos["sede"], datos["ciudad"])
    tipo_ticket, tipo_actividad = tipos_probables(datos)
    tecnicos = []
    for nombre in (datos["firmantes_tecnicos"] or [datos["tecnico"]]) + [datos["gestor"]]:
        u = tecnico_de(nombre) if nombre else None
        if u and u not in tecnicos:
            tecnicos.append(u)
    fin = datos["fecha"].time() if datos["fecha"] else time(12, 0)
    fin = time(fin.hour, 0 if fin.minute < 30 else 30)
    inicio = (datetime.combine(datetime.today(), fin) - timedelta(hours=2)).time()
    abiertos = []
    if empresa:
        abiertos = list(Ticket.objects.filter(empresa=empresa).exclude(estado__in=Ticket.ESTADOS_FINALES)
                        .select_related("sede").order_by("-creado")[:15])
        abiertos.sort(key=lambda t: (t.sede_id != (sede.pk if sede else None),))
    sistema = datos["sistema"] or ""
    asunto = (f"{datos['actividad'] or 'Visita'} {sistema} · {datos['sede'] or (sede.nombre if sede else '')}"
              f" (visita no programada)").strip()
    return {
        "datos": datos, "existente": existente, "empresa": empresa, "sede": sede,
        "categoria": categoria_probable(sistema, datos["diagnostico"]), "tipo_ticket": tipo_ticket,
        "tipo_actividad": tipo_actividad, "tecnicos": tecnicos, "fecha": datos["fecha"].date() if datos["fecha"] else None,
        "inicio": inicio, "fin": fin, "abiertos": abiertos, "asunto": re.sub(r"\s+", " ", asunto)[:200],
    }


def _correos_cliente(empresa):
    correos = getattr(empresa, "correos_aprobacion", None) or []
    if callable(correos):
        correos = correos()
    return "; ".join(correos)[:500]


def registrar(archivo, *, empresa, sede, categoria, tipo_ticket, tipo_actividad, asunto, fecha, inicio, fin,
              encargados, usuario, ticket=None):
    """Crea (o usa) el ticket, la actividad no programada y el acta. Devuelve (ticket, actividad, acta, avisos)."""
    from tickets.models import Seguimiento, Ticket

    datos = leer(archivo)
    with transaction.atomic():
        nuevo = ticket is None
        if nuevo:
            ticket = Ticket.objects.create(
                empresa=empresa, sede=sede, solicitante=usuario, radicado_por=usuario,
                departamento=(sede.departamento if sede else ""), municipio=(sede.ciudad if sede else datos["ciudad"])[:100],
                direccion=(sede.direccion if sede else ""), tipo=tipo_ticket, categoria=categoria, asunto=asunto[:200],
                descripcion=(f"Visita no programada: se atendió el {fecha:%d/%m/%Y} aprovechando la cercanía con otra "
                             f"visita del cronograma. Acta de SafetyTrack N.º {datos['numero']}.\n\n"
                             f"Diagnóstico: {datos['diagnostico']}").strip(),
                impacto=Ticket.Impacto.BAJA, contacto_nombre=datos["recibio"][:150],
                contacto_email=_correos_cliente(empresa),
                estado=Ticket.Estado.RECEPCIONADO,
            )
            ticket.asignar_prioridad_inicial()
            ticket.save(update_fields=["prioridad"])
            Seguimiento.objects.create(ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.CREACION, interno=True,
                                       mensaje=f"Ticket registrado después de la visita desde el acta N.º {datos['numero']} "
                                               "de SafetyTrack (visita no programada).")
        actividad = Actividad.objects.create(
            ticket=ticket, fecha=fecha, hora_inicio=inicio, hora_fin=fin, cliente=ticket.empresa.razon_social,
            sede=(ticket.sede.nombre if ticket.sede else datos["sede"])[:200],
            actividad=(datos["diagnostico"] or asunto)[:2000], tipo=tipo_actividad,
            linea=(categoria.nombre if categoria else "Otro")[:60], notificar_a=ticket.contacto_email[:500],
            horario_confirmado=True, autorizacion=Actividad.Autorizacion.ACEPTADA, no_programada=True,
        )
        actividad.encargados.set(encargados)
        acta, avisos = crear(ticket, archivo, usuario)
        momento = timezone.make_aware(datetime.combine(fecha, inicio))
        ticket.visita_programada = momento
        if encargados and not ticket.asignado_a_id:
            ticket.asignado_a = encargados[0]
        ticket.save(update_fields=["visita_programada", "asignado_a", "actualizado"])
        ticket.cambiar_estado(Ticket.Estado.VISITA_EJECUTADA, usuario,
                              f"Visita no programada del {fecha:%d/%m/%Y} registrada con el acta N.º {acta.numero}.",
                              interno=True)
    return ticket, actividad, acta, avisos
