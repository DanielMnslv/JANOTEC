"""Novedades de la central de monitoreo (18/12/2026): subir el reporte diario, ver el cruce con correos, tickets y
visitas programadas, asignar la sede de una cuenta, radicar el ticket o cerrar la novedad."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import Sede
from tickets.models import Ticket

from . import monitoreo
from .models import NovedadMonitoreo, ReporteMonitoreo
from .permisos import correos_requerido

E = NovedadMonitoreo.Estado
MAX_ARCHIVO = 5 * 1024 * 1024


def _sedes():
    return (Sede.objects.filter(activa=True, empresa__activa=True)
            .select_related("empresa").order_by("empresa__razon_social", "nombre"))


@login_required
@correos_requerido
def tablero(request):
    """Lo pendiente de la central, agrupado por sede, con el cruce; y el formulario para subir el reporte."""
    grupos = monitoreo.cruce(monitoreo.pendientes())
    return render(request, "buzon/monitoreo.html", {
        "grupos": grupos, "sin_sede": [g for g in grupos if not g.sede],
        "con_sede": [g for g in grupos if g.sede],
        "reportes": ReporteMonitoreo.objects.select_related("subido_por")[:10],
        "sedes": _sedes(),
    })


@login_required
@correos_requerido
@require_POST
def subir(request):
    archivo = request.FILES.get("archivo")
    if not archivo:
        messages.error(request, "Elija el archivo de Excel del reporte.")
        return redirect("buzon:monitoreo")
    if not archivo.name.lower().endswith(monitoreo.EXTENSIONES):
        messages.error(request, "El reporte debe ser un Excel .xlsx (si es .xls, ábralo y guárdelo como .xlsx).")
        return redirect("buzon:monitoreo")
    if archivo.size > MAX_ARCHIVO:
        messages.error(request, "El archivo pesa más de 5 MB: no parece el reporte de la central.")
        return redirect("buzon:monitoreo")
    try:
        reporte = monitoreo.importar(archivo.read(), archivo.name, ReporteMonitoreo.Origen.SUBIDO, usuario=request.user)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("buzon:monitoreo")
    messages.success(request, f"Reporte del {reporte.fecha:%d/%m/%Y} leído: {reporte.filas} fila(s), {reporte.nuevas} "
                              f"novedad(es) nueva(s) y {reporte.repetidas} que ya estaban.")
    return redirect(reporte)


@login_required
@correos_requerido
def reporte(request, pk):
    """El cruce de un reporte: qué es nuevo, qué ya llegó (por correo o en días anteriores), qué falta en este."""
    r = get_object_or_404(ReporteMonitoreo.objects.select_related("subido_por"), pk=pk)
    resultados = {d["novedad"]: d["resultado"] for d in r.detalle}
    novedades = list(NovedadMonitoreo.objects.filter(pk__in=resultados)
                     .select_related("sede__empresa", "empresa", "ticket", "reporte"))
    for n in novedades:
        n.resultado = resultados.get(n.pk)
    grupos = monitoreo.cruce(novedades)
    # El otro reporte del mismo día (p. ej. el que llegó por correo): lo que trae y este no
    otros = ReporteMonitoreo.objects.filter(fecha=r.fecha).exclude(pk=r.pk)
    en_otros = {d["novedad"] for o in otros for d in o.detalle} - set(resultados)
    solo_en_otro = list(NovedadMonitoreo.objects.filter(pk__in=en_otros).select_related("sede__empresa"))
    # Lo que seguía pendiente de días anteriores y este reporte no trae
    faltan = list(monitoreo.pendientes().filter(ausente_desde__isnull=False, ausente_desde__lte=r.fecha)
                  .exclude(pk__in=resultados).exclude(pk__in=en_otros))
    return render(request, "buzon/monitoreo_reporte.html", {
        "r": r, "grupos": grupos, "otros": otros, "solo_en_otro": solo_en_otro, "faltan": faltan, "sedes": _sedes(),
    })


@login_required
@correos_requerido
def radicar(request):
    """Abre el formulario de radicación con las novedades de una sede (ids separados por coma)."""
    ids = request.GET.get("novedades", "")
    if not monitoreo.novedades_para_radicar(request.user, ids):
        messages.error(request, "Esas novedades ya tienen ticket o se cerraron.")
        return redirect("buzon:monitoreo")
    return redirect(f"{reverse('nuevo_ticket')}?novedades={ids}")


@login_required
@correos_requerido
@require_POST
def gestionar(request, pk):
    n = get_object_or_404(NovedadMonitoreo.objects.select_related("sede__empresa"), pk=pk)
    accion = request.POST.get("accion")
    nota = request.POST.get("nota", "").strip()
    volver = request.POST.get("volver") or reverse("buzon:monitoreo")
    if not volver.startswith("/"):
        volver = reverse("buzon:monitoreo")
    if accion == "sede":
        sede = Sede.objects.filter(pk=request.POST.get("sede") or 0).select_related("empresa").first()
        if not sede:
            messages.error(request, "Elija la sede.")
            return redirect(volver)
        cambiadas = monitoreo.asignar_sede(n, sede, request.user)
        messages.success(request, f"«{n.cuenta}» es {sede.empresa} · {sede.nombre}: quedó guardado para los próximos "
                                  f"reportes ({cambiadas} novedad(es) corregida(s)).")
    elif accion == "vincular":
        radicado = request.POST.get("radicado", "").strip().upper()
        ticket = Ticket.objects.filter(radicado=radicado).first()
        if not ticket:
            messages.error(request, f"No existe el ticket {radicado or '(vacío)'}.")
            return redirect(volver)
        n.gestionar(E.TICKET, request.user, nota or f"Se atiende en {ticket.radicado}.", ticket=ticket)
        messages.success(request, f"La novedad quedó unida al ticket {ticket.radicado}.")
    elif accion == "resuelta":
        n.gestionar(E.RESUELTA, request.user, nota or "Resuelta.")
        messages.success(request, "Marcada como resuelta.")
    elif accion == "descartar":
        n.gestionar(E.DESCARTADA, request.user, nota)
        messages.success(request, "Descartada: si la central la vuelve a reportar, sale como novedad nueva.")
    elif accion == "reabrir":
        n.ausente_desde = None
        n.gestionar(E.ABIERTA, request.user, nota)
        messages.info(request, "Volvió a «Por programar».")
    else:
        messages.error(request, "Acción no válida.")
    return redirect(volver)
