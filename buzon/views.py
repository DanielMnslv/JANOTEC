"""Bandeja de correos de clientes: revisar, crear el ticket, marcar como gestionado o descartar."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from tickets.models import Ticket

from . import imap
from .models import CorreoCliente, EstadoBuzon
from .permisos import correos_requerido

E = CorreoCliente.Estado
FILTROS = [("nuevo", "Por revisar"), ("ticket", "Con ticket"), ("atendido", "Gestionados"),
           ("descartado", "Descartados"), ("todos", "Todos")]


@login_required
@correos_requerido
def bandeja(request):
    filtro = request.GET.get("estado") if request.GET.get("estado") in dict(FILTROS) else "nuevo"
    correos = CorreoCliente.objects.select_related("empresa", "ticket").prefetch_related("empresas")
    if filtro != "todos":
        correos = correos.filter(estado=filtro)
    conteo = {e: CorreoCliente.objects.filter(estado=e).count() for e in E.values}
    return render(request, "buzon/bandeja.html", {
        "correos": correos[:200], "filtro": filtro, "filtros": FILTROS, "conteo": conteo,
        "estado_buzon": EstadoBuzon.objects.order_by("-revisado").first(), "configurado": imap.configurado(),
    })


@login_required
@correos_requerido
def correo(request, pk):
    c = get_object_or_404(CorreoCliente.objects.select_related("empresa", "ticket", "gestionado_por"), pk=pk)
    empresas = list(c.empresas.all())
    abiertos = (Ticket.objects.filter(empresa__in=empresas, estado__in=Ticket.ESTADOS_ABIERTOS)
                .select_related("empresa", "sede").order_by("-creado")[:10]) if empresas else []
    return render(request, "buzon/correo.html", {"c": c, "empresas": empresas, "abiertos": abiertos})


@login_required
@correos_requerido
def crear_ticket(request, pk):
    """Abre el formulario de radicación con los datos del correo; al guardarlo, el aviso queda con su ticket."""
    c = get_object_or_404(CorreoCliente, pk=pk)
    datos = {"correo": c.pk}
    empresa = request.GET.get("empresa") or (c.empresa_id or "")
    if empresa:
        datos["empresa"] = empresa
    return redirect(f"{reverse('nuevo_ticket')}?{urlencode(datos)}")


@login_required
@correos_requerido
@require_POST
def gestionar(request, pk):
    c = get_object_or_404(CorreoCliente, pk=pk)
    accion = request.POST.get("accion")
    nota = request.POST.get("nota", "").strip()
    if accion == "vincular":
        radicado = request.POST.get("radicado", "").strip().upper()
        ticket = Ticket.objects.filter(radicado=radicado).first()
        if not ticket:
            messages.error(request, f"No existe el ticket {radicado or '(vacío)'}.")
            return redirect(c)
        c.gestionar(E.TICKET, request.user, nota or f"Ya estaba en {ticket.radicado}.", ticket=ticket)
        messages.success(request, f"Quedó unido al ticket {ticket.radicado}.")
    elif accion == "atendido":
        c.gestionar(E.ATENDIDO, request.user, nota)
        messages.success(request, "Marcado como gestionado.")
    elif accion == "descartar":
        c.gestionar(E.DESCARTADO, request.user, nota)
        messages.success(request, "Descartado: no vuelve a salir, salvo que el cliente escriba otra vez en ese hilo.")
    elif accion == "reabrir":
        c.gestionar(E.NUEVO, request.user, nota)
        messages.info(request, "Volvió a «Por revisar».")
    else:
        messages.error(request, "Acción no válida.")
        return redirect(c)
    return redirect(reverse("buzon:bandeja"))


def correo_para_radicar(usuario, valor):
    """El aviso desde el que se está radicando (solo para quien ve los correos), o None."""
    from .permisos import ve_correos
    if not valor or not ve_correos(usuario):
        return None
    try:
        return CorreoCliente.objects.filter(pk=int(valor)).first()
    except (TypeError, ValueError):
        return None


def iniciales_de(c, empresa_id=None):
    """Datos del formulario de radicación sacados del correo."""
    empresas = {e.pk: e for e in c.empresas.all()}
    empresa = empresas.get(int(empresa_id)) if str(empresa_id or "").isdigit() else None
    empresa = empresa or c.empresa
    from .procesar import asunto_limpio
    descripcion = c.cuerpo.strip()
    if c.adjuntos:
        descripcion += "\n\nAdjuntos en el correo: " + ", ".join(c.adjuntos)
    iniciales = {
        "contacto_nombre": c.remitente_nombre or c.remitente.split("@")[0],
        "contacto_email": c.remitente,
        "falla_nombre": asunto_limpio(c.asunto)[:120],
        "descripcion": descripcion,
    }
    if c.telefono:
        iniciales["contacto_telefono"] = c.telefono
    from .clientes import central_de_monitoreo
    if c.remitente in central_de_monitoreo():
        # 23/12/2026: la central solo reporta la novedad: el contacto del ticket es el cliente (quien aprueba el ingreso
        # o su encargado), así la autorización de ingreso y las respuestas no le llegan a la central
        iniciales.pop("contacto_telefono", None)
        iniciales["descripcion"] = f"Reportado por la central de monitoreo ({c.remitente}).\n\n" + descripcion
        encargado = empresa.encargado if empresa else None
        correo = ((empresa.correos_aprobacion or [""])[0] if empresa else "") or (encargado.correo if encargado else "") \
            or (empresa.email_contacto if empresa else "")
        nombre = encargado.nombre if encargado and encargado.correo.lower() == correo.lower() else ""
        iniciales["contacto_email"] = correo
        iniciales["contacto_nombre"] = nombre or (correo.split("@")[0] if correo else "")
    if empresa:
        iniciales["empresa_nombre"] = empresa.razon_social
    if c.clase == CorreoCliente.Clase.COTIZACION:
        iniciales["tipo"] = Ticket.Tipo.REQUERIMIENTO
    return iniciales


def ticket_creado(c, ticket, usuario):
    """Une el aviso al ticket recién radicado y deja la nota interna de dónde salió."""
    from tickets.models import Seguimiento
    c.gestionar(E.TICKET, usuario, f"Radicado como {ticket.radicado}.", ticket=ticket)
    Seguimiento.objects.create(
        ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
        mensaje=f"Radicado desde el correo de {c.remitente_nombre or c.remitente} ({c.remitente}) del "
                f"{c.recibido:%d/%m/%Y %H:%M}: «{c.asunto}».")
