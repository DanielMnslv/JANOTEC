"""Lo que el asistente revisa en los datos, sin IA y sin costo.

- ``alertas()``: lo que hay por programar la semana que viene (correos, central de monitoreo y tickets, sin
  repetir) y lo que hoy se está quedando atrás (tickets quietos, visitas próximas incompletas, documentos por
  vencer, sedes que reinciden, calificaciones bajas, aplazamientos repetidos y datos incompletos).
- ``resumen_periodo(desde, hasta)``: las cifras de un periodo y su comparación con el periodo anterior, para el
  informe de mejora.

Los clientes «PRUEBA…» no cuentan: son datos de prueba. Nada aquí cambia datos.
"""
import os
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from django.db.models import Avg, Count, Max, Q
from django.urls import reverse
from django.utils import timezone

from accounts.models import EncargadoCliente, Empresa, Sede, Usuario
from cronograma.models import Actividad, DocumentoPersonal, SolicitudViaticos
from tickets.models import Aplazamiento, Ticket

LIMITE = 15  # ítems que se muestran por alerta


def _entero(variable, por_defecto):
    try:
        return max(1, int(os.environ.get(variable, "") or por_defecto))
    except ValueError:
        return por_defecto


def _reales(qs, campo="empresa__"):
    """Sin los clientes de prueba."""
    return qs.exclude(**{f"{campo}razon_social__istartswith": "PRUEBA"})


@dataclass
class Alerta:
    clave: str
    titulo: str
    ayuda: str
    total: int = 0
    items: list = field(default_factory=list)  # (texto, url)
    gravedad: str = "media"  # «alta» o «media»

    def a_dict(self):
        """Para el informe. Los documentos del personal van sin ejemplos (llevan nombres de personas), y lo que hay
        por programar también (trae asuntos de correos que escribió gente de fuera)."""
        ejemplos = [] if self.clave in ("documentos", "programar") else [texto for texto, _url in self.items[:5]]
        return {"clave": self.clave, "titulo": self.titulo, "total": self.total, "ejemplos": ejemplos}


def _ticket(t, extra=""):
    nombre = t.sede.nombre if t.sede_id else t.empresa.razon_social
    return f"{t.radicado} · {t.empresa.razon_social}{' · ' + nombre if t.sede_id else ''} · {extra or t.asunto}"[:200], \
        t.get_absolute_url()


def tickets_quietos(hoy):
    dias = _entero("ASISTENTE_DIAS_QUIETO", 5)
    limite = timezone.now() - timedelta(days=dias)
    qs = (_reales(Ticket.objects.filter(estado__in=Ticket.ESTADOS_ABIERTOS))
          .annotate(ultimo=Max("seguimientos__creado")).filter(Q(ultimo__lt=limite) | Q(ultimo__isnull=True),
                                                               actualizado__lt=limite)
          .select_related("empresa", "sede").order_by("actualizado"))
    a = Alerta("quietos", f"Tickets abiertos sin movimiento hace más de {dias} días",
               "Ni un comentario ni un cambio de estado. Conviene moverlos o explicar en una nota por qué esperan.",
               qs.count(), gravedad="alta")
    for t in qs[:LIMITE]:
        a.items.append(_ticket(t, f"{t.get_estado_display()}, quieto desde el {timezone.localtime(t.ultimo or t.actualizado):%d/%m}"))
    return a


def sin_recepcionar(hoy):
    qs = (_reales(Ticket.objects.filter(estado=Ticket.Estado.GENERADO, creado__lt=timezone.now() - timedelta(days=1)))
          .select_related("empresa", "sede").order_by("creado"))
    a = Alerta("sin_recepcionar", "Tickets generados hace más de un día sin recepcionar",
               "El cliente no ha recibido respuesta. Recepcionar le confirma que se está atendiendo.", qs.count(),
               gravedad="alta")
    a.items = [_ticket(t, f"radicado el {timezone.localtime(t.creado):%d/%m}") for t in qs[:LIMITE]]
    return a


def visitas_incompletas(hoy):
    """Actividades de los próximos 7 días con algo pendiente: autorización, técnico, vehículo o viáticos."""
    fin = hoy + timedelta(days=7)
    qs = (Actividad.objects.filter(fecha__gte=hoy, fecha__lte=fin).exclude(tipo=Actividad.Tipo.INTERNA)
          .exclude(cliente__istartswith="PRUEBA").select_related("ticket").prefetch_related("encargados")
          .order_by("fecha", "hora_inicio"))
    a = Alerta("visitas", "Visitas de los próximos 7 días con algo pendiente",
               "Cada una puede caerse el mismo día si no se resuelve antes.", gravedad="alta")
    for act in qs:
        faltas = []
        if act.autorizacion == Actividad.Autorizacion.SIN_ENVIAR:
            faltas.append("autorización sin enviar")
        elif act.autorizacion == Actividad.Autorizacion.ENVIADA:
            faltas.append("el cliente no ha respondido la autorización")
        elif act.autorizacion == Actividad.Autorizacion.RECHAZADA:
            faltas.append("el cliente rechazó la autorización")
        if not act.encargados.all():
            faltas.append("sin técnico asignado")
        if act.vehiculo and not act.vehiculo_placa:
            faltas.append("pide vehículo y no tiene placa")
        if act.viaticos and act.ticket_id and not SolicitudViaticos.objects.filter(
                ticket_id=act.ticket_id, fecha=act.fecha).exclude(estado=SolicitudViaticos.Estado.CANCELADA).exists():
            faltas.append("pide viáticos y no hay solicitud")
        if faltas:
            a.total += 1
            if len(a.items) < LIMITE:
                a.items.append((f"{act.fecha:%d/%m} · {act.cliente}{' · ' + act.sede if act.sede else ''}: {', '.join(faltas)}",
                                reverse("cronograma:semana") + f"?d={act.fecha.isoformat()}"))
    return a


def documentos_por_vencer(hoy):
    dias = _entero("ASISTENTE_DIAS_DOCUMENTOS", 15)
    qs = (DocumentoPersonal.objects.filter(actual=True, usuario__is_active=True, vigente_hasta__isnull=False,
                                           vigente_hasta__lte=hoy + timedelta(days=dias))
          .select_related("usuario").order_by("vigente_hasta"))
    a = Alerta("documentos", f"Documentos del personal vencidos o que vencen en {dias} días",
               "Van en la autorización de ingreso: si están vencidos, el cliente puede negar la entrada.", qs.count())
    for d in qs[:LIMITE]:
        estado = "vencido" if d.vigente_hasta < hoy else "vence"
        a.items.append((f"{d.usuario.get_full_name() or d.usuario.username} · {d.get_tipo_display()} · {estado} el {d.vigente_hasta:%d/%m/%Y}",
                        reverse("cronograma:documentos")))
    return a


def sedes_reincidentes(hoy):
    dias, veces = 60, _entero("ASISTENTE_VECES_REINCIDENCIA", 3)
    qs = (_reales(Ticket.objects.filter(creado__gte=timezone.now() - timedelta(days=dias), area=Ticket.Area.TECNICA,
                                         sede__isnull=False).exclude(tipo=Ticket.Tipo.COTIZACION))
          .values("sede", "sede__nombre", "empresa__razon_social").annotate(n=Count("id")).filter(n__gte=veces)
          .order_by("-n"))
    a = Alerta("reincidencia", f"Sedes con {veces} o más tickets técnicos en {dias} días",
               "Puede ser un equipo que conviene cambiar o un mantenimiento que no está alcanzando.", qs.count())
    a.items = [(f"{s['empresa__razon_social']} · {s['sede__nombre']}: {s['n']} tickets", "") for s in qs[:LIMITE]]
    return a


def calificaciones_bajas(hoy):
    qs = (_reales(Ticket.objects.filter(calificacion__isnull=False, calificacion__lte=6,
                                         fecha_calificacion__gte=timezone.now() - timedelta(days=30)))
          .select_related("empresa", "sede").order_by("-fecha_calificacion"))
    a = Alerta("calificaciones", "Calificaciones de 6 o menos en los últimos 30 días",
               "Una llamada al cliente a tiempo suele recuperar la relación.", qs.count())
    a.items = [_ticket(t, f"calificó {t.calificacion}/10") for t in qs[:LIMITE]]
    return a


def aplazados(hoy):
    qs = (_reales(Ticket.objects.filter(estado__in=Ticket.ESTADOS_ABIERTOS, veces_aplazado__gte=2))
          .select_related("empresa", "sede").order_by("-veces_aplazado"))
    a = Alerta("aplazados", "Tickets abiertos aplazados dos veces o más",
               "Revise el motivo de los aplazamientos: si se repite, hay algo que resolver antes de reprogramar.",
               qs.count())
    a.items = [_ticket(t, f"aplazado {t.veces_aplazado} veces") for t in qs[:LIMITE]]
    return a


def datos_incompletos(hoy):
    a = Alerta("datos", "Datos incompletos que afectan correos y reportes",
               "Se corrigen en Configuración. Sin correo, los avisos no le llegan a esa persona.")
    revisar = [
        (_reales(Sede.objects.filter(activa=True, ciudad=""), "empresa__"), "sedes activas sin municipio",
         "admin:accounts_sede_changelist"),
        (_reales(Empresa.objects.filter(activa=True, es_prospecto=False).filter(Q(nit__isnull=True) | Q(nit="")), ""),
         "empresas cliente sin NIT", "admin:accounts_empresa_changelist"),
        (Usuario.objects.filter(is_active=True, email="").exclude(rol=Usuario.Rol.CLIENTE),
         "usuarios internos activos sin correo", "admin:accounts_usuario_changelist"),
        (_reales(EncargadoCliente.objects.filter(activo=True, correo=""), "empresa__"),
         "encargados de cliente sin correo", "admin:accounts_encargadocliente_changelist"),
    ]
    for qs, texto, url in revisar:
        n = qs.count()
        if n:
            a.total += n
            try:
                enlace = reverse(url)
            except Exception:  # noqa: BLE001 — si el modelo no está en el admin, la alerta sale sin enlace
                enlace = ""
            a.items.append((f"{n} {texto}", enlace))
    return a


def por_programar(hoy):
    """18/12/2026: lo que conviene poner en el cronograma de la semana que viene, sin repetir: correos de clientes,
    fallas de la central de monitoreo y tickets listos para programar (buzon/programar.py)."""
    from buzon.programar import por_programar as lista
    renglones = lista(hoy)
    a = Alerta("programar", "Actividades por programar la próxima semana",
               "Lo que piden los clientes por correo, lo que reporta la central de monitoreo y los tickets listos. "
               "Si el cliente y la central hablan de la misma sede, sale una sola vez.", len(renglones), gravedad="alta")
    a.items = [(r.renglon()[:240], r.url) for r in renglones[:LIMITE]]
    return a


REVISIONES = [por_programar, sin_recepcionar, tickets_quietos, visitas_incompletas, documentos_por_vencer, aplazados,
              calificaciones_bajas, sedes_reincidentes, datos_incompletos]


def alertas(hoy=None):
    """Todas las alertas con algo que mostrar, primero las de gravedad alta."""
    hoy = hoy or timezone.localdate()
    resultado = [r(hoy) for r in REVISIONES]
    return sorted((a for a in resultado if a.total), key=lambda a: a.gravedad != "alta")


# --- Cifras de un periodo para el informe de mejora --------------------------------------------------------------
def _cifras(desde, hasta):
    inicio = timezone.make_aware(datetime.combine(desde, time.min))
    fin = timezone.make_aware(datetime.combine(hasta + timedelta(days=1), time.min))
    creados = _reales(Ticket.objects.filter(creado__gte=inicio, creado__lt=fin))
    cerrados = _reales(Ticket.objects.filter(fecha_cierre__gte=inicio, fecha_cierre__lt=fin))
    calificados = _reales(Ticket.objects.filter(fecha_calificacion__gte=inicio, fecha_calificacion__lt=fin,
                                                calificacion__isnull=False))
    aplazamientos = _reales(Aplazamiento.objects.filter(creado__gte=inicio, creado__lt=fin), "ticket__empresa__")
    dias_cierre = [(t.fecha_cierre - t.creado).total_seconds() / 86400 for t in cerrados.only("creado", "fecha_cierre")]
    actividades = Actividad.objects.filter(fecha__gte=desde, fecha__lte=hasta).exclude(cliente__istartswith="PRUEBA")
    return {
        "tickets_creados": creados.count(),
        "tickets_cerrados": cerrados.count(),
        "creados_por_tipo": {Ticket.Tipo(r["tipo"]).label: r["n"] for r in creados.values("tipo").annotate(n=Count("id"))},
        "dias_promedio_hasta_cierre": round(sum(dias_cierre) / len(dias_cierre), 1) if dias_cierre else None,
        "calificacion_promedio": round(calificados.aggregate(p=Avg("calificacion"))["p"], 1) if calificados.exists() else None,
        "calificaciones": calificados.count(),
        "aplazamientos": aplazamientos.count(),
        "aplazamientos_por_motivo": {Aplazamiento.Motivo(r["motivo"]).label: r["n"]
                                     for r in aplazamientos.values("motivo").annotate(n=Count("id"))},
        "actividades_programadas": actividades.count(),
        "autorizaciones_rechazadas": actividades.filter(autorizacion=Actividad.Autorizacion.RECHAZADA).count(),
        "clientes_con_mas_tickets": [f"{r['empresa__razon_social']} ({r['n']})" for r in
                                     creados.values("empresa__razon_social").annotate(n=Count("id")).order_by("-n")[:5]],
    }


def resumen_periodo(desde, hasta):
    """Cifras del periodo, del periodo anterior de igual largo y las alertas de hoy, listas para guardar en JSON."""
    largo = (hasta - desde).days + 1
    return {
        "periodo": {"desde": desde.isoformat(), "hasta": hasta.isoformat()},
        "actual": _cifras(desde, hasta),
        "anterior": _cifras(desde - timedelta(days=largo), desde - timedelta(days=1)),
        "alertas": [a.a_dict() for a in alertas(hasta)],
    }
