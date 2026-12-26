"""Vistas de la plataforma de tickets.

Organización del archivo (cada bloque tiene su separador):
- Ayudantes comunes y el inicio, que lleva a cada rol a su bandeja.
- Portal del cliente: sus solicitudes, radicar, responder, confirmar la solución, calificar y cancelar.
- Detalle del ticket (compartido por todos los roles) y descarga de adjuntos.
- Panel del área técnica: bandeja y gestión del ticket (los indicadores están en tickets/centro.py).
- Historial de servicio: consulta de actas y sus evidencias.
- Acta de soporte: diligenciarla en la visita, vincularla o desvincularla del ticket y sus archivos.
- Oportunidades comerciales detectadas en campo.
- Recepción, verificación y edición del ticket por el área técnica.
- Etapas del servicio, informe técnico (borrador por zonas y PDF) y pasos omitidos.
- Aplazamiento de una visita programada.

Quién puede ver o hacer qué se decide en tickets/permisos.py; las vistas solo lo aplican.
"""

import os
import re
from hashlib import sha256
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import Empresa

from . import cierre, etapas, mi_dia as agenda, notificaciones, pasos, reincidencia
from .forms import (
    ActaForm,
    AplazarForm,
    CalificacionForm,
    EquipoActaFormSet,
    FiltroActasForm,
    FiltroTicketsForm,
    GestionForm,
    InformeBorradorForm,
    RadicacionForm,
    RespuestaClienteForm,
)
from .models import (
    ActaSoporte, Adjunto, EquipoActa, EvidenciaActa, FirmaActa, FotoEquipo, InformeBorrador, OportunidadComercial, Seguimiento, Ticket,
)
from .permisos import (
    actas_visibles, cliente_requerido, comercial_o_supervisor, gestiona_ticket, obtener_ticket, personal_requerido,
    radicador_requerido, supervisor_requerido, tickets_visibles,
)

E = Ticket.Estado


def _inicio_del_dia(dia):
    """Medianoche local como datetime con zona horaria.

    Se filtra por rangos (y no con __date / __year) porque MySQL sin las tablas
    de zonas horarias cargadas devuelve NULL en esas conversiones.
    """
    return timezone.make_aware(datetime.combine(dia, time.min))


def _guardar_adjuntos(ticket, archivos, usuario, seguimiento=None):
    """Guarda los archivos subidos como adjuntos del ticket, y de la respuesta del historial si viene."""
    for archivo in archivos:
        Adjunto.objects.create(
            ticket=ticket,
            seguimiento=seguimiento,
            archivo=archivo,
            nombre_original=archivo.name[:255],
            tamano=archivo.size,
            subido_por=usuario,
        )


ESTADOS_POR_ATENDER = [E.EN_CRONOGRAMA, E.AUTORIZADO]


def _filtrar(qs, form, usuario):
    """Aplica a la bandeja los filtros del formulario: texto, estado (o los grupos «abiertos» y «por atender»),
    tipo, prioridad, cliente y responsable («mios» o «sin» asignar).
    """
    if not form.is_valid():
        return qs
    d = form.cleaned_data
    if d.get("q"):
        q = d["q"].strip()
        qs = qs.filter(
            Q(radicado__icontains=q) | Q(asunto__icontains=q) | Q(descripcion__icontains=q)
            | Q(empresa__razon_social__icontains=q)
        )
    if d.get("estado") == "abiertos":
        qs = qs.filter(estado__in=Ticket.ESTADOS_ABIERTOS + [E.VISITA_EJECUTADA])
    elif d.get("estado") == "por_atender":  # en el cronograma y aún sin acta: lo que el técnico tiene por hacer
        qs = qs.filter(estado__in=ESTADOS_POR_ATENDER)
    elif d.get("estado") == "por_programar":  # recepcionados o pendientes de nueva visita
        qs = qs.filter(estado__in=Ticket.ESTADOS_PROGRAMABLES)
    elif d.get("estado"):
        qs = qs.filter(estado=d["estado"])
    if d.get("tipo"):
        qs = qs.filter(tipo=d["tipo"])
    if d.get("prioridad"):
        qs = qs.filter(prioridad=d["prioridad"])
    if d.get("empresa"):
        qs = qs.filter(empresa=d["empresa"])
    asignado = d.get("asignado")
    if asignado == "mios":
        qs = qs.filter(asignado_a=usuario)
    elif asignado == "sin":
        qs = qs.filter(asignado_a__isnull=True)
    elif asignado:
        qs = qs.filter(asignado_a_id=asignado)
    return qs


@login_required
def inicio(request):
    """Lleva a cada área a «Mi día» (sus pendientes); quien no tiene «Mi día» va a su bandeja: el cliente y la central
    de atención a sus solicitudes.
    """
    if agenda.tiene_mi_dia(request.user):
        # 10/12/2026: sin «Mi día» en el menú, se abre la primera área (dirección: Gestión, donde está «Por aprobar»)
        from .context_processors import empresa

        areas = empresa(request)["menu"]["areas"]
        if areas:
            gestion = next((a for a in areas if a["area"] == "gestion"), None)
            destino = gestion if request.user.es_direccion and not request.user.is_superuser and gestion else areas[0]
            return redirect(destino["url"])
    if request.user.es_personal:
        return redirect("panel")
    if request.user.es_bodega:  # también la de bodega que atiende lo comercial (tiene el enlace en la barra)
        return redirect("inventario:panel")
    if request.user.es_comercial:
        return redirect("comercial:bandeja")
    if request.user.es_administrativo:
        return redirect("comercial:propuestas")
    if request.user.es_financiera:
        return redirect("inventario:financiera")
    if request.user.es_sst:  # 11/12/2026: SST y SIG
        return redirect("cronograma:acompanamientos_sst")
    return redirect("mis_tickets")  # cliente y central de atención


@login_required
def mi_dia(request):
    """«Mi día»: lo que le toca resolver hoy al área de quien entra, cada pendiente con el botón del siguiente paso.

    Dirección ve un solo grupo, «Por aprobar». Al entrar se revisan, si toca, el cierre automático y las alertas de
    inventario (lo mismo que hace el panel técnico).
    """
    if not agenda.tiene_mi_dia(request.user):
        return redirect("inicio")
    cierre.revisar_si_toca()
    from inventario import alertas
    alertas.revisar_si_toca()
    from comercial import sin_respuesta
    sin_respuesta.revisar_si_toca()
    areas = agenda.pendientes(request.user)
    grupos = [g for a in areas for g in a["grupos"]]
    # Pocas tarjetas: con más de 4 grupos (quien cubre varias áreas) solo salen las que tienen algo pendiente
    tarjetas = grupos if len(grupos) <= 4 else [g for g in grupos if g["items"]]
    return render(request, "tickets/mi_dia.html", {
        "areas": areas, "tarjetas": tarjetas, "total": sum(len(g["items"]) for g in grupos), "hoy": timezone.localdate(),
    })


@login_required
def asignados_a_mi(request):
    """Tickets que el área técnica dejó en manos de comercial, bodega, central o dirección."""
    if not request.user.es_interno:
        raise PermissionDenied
    tickets = (tickets_visibles(request.user).filter(asignado_a=request.user, estado__in=Ticket.ESTADOS_ABIERTOS)
               .order_by("-actualizado"))
    return render(request, "tickets/asignados.html", {"tickets": tickets})


@login_required
def buscar_radicado(request):
    """Abre el ticket del radicado escrito, si está entre los que el usuario puede ver."""
    radicado = request.GET.get("radicado", "").strip().upper()
    if not radicado:
        return redirect("inicio")
    ticket = tickets_visibles(request.user).filter(radicado=radicado).first()
    if ticket:
        return redirect(ticket)
    messages.warning(request, f"No se encontró el radicado {radicado} entre sus solicitudes.")
    return redirect("inicio")


# ============================================================================
# Portal del cliente
# ============================================================================
@login_required
@radicador_requerido
def mis_tickets(request):
    """Cliente: las solicitudes de su empresa. Central de atención y comercial: las que radicaron."""
    cierre.revisar_si_toca()
    base = tickets_visibles(request.user)
    if not request.user.es_cliente:
        base = base.filter(radicado_por=request.user)
    form = FiltroTicketsForm(request.GET or None, para_personal=False)
    qs = _filtrar(base, form, request.user)
    resumen = {
        "abiertos": base.filter(estado__in=Ticket.ESTADOS_ABIERTOS).count(),
        "programadas": base.filter(estado__in=[E.EN_CRONOGRAMA, E.AUTORIZADO]).count(),
        "por_confirmar": base.filter(estado=E.VISITA_EJECUTADA).count(),
        "cerrados": base.filter(estado__in=Ticket.ESTADOS_FINALES).count(),
    }
    # Como un correo: lo último que llegó, primero
    pagina = Paginator(qs.order_by("-creado", "-id"), 15).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "tickets/cliente_lista.html",
        {"pagina": pagina, "form": form, "resumen": resumen, "params": params.urlencode()},
    )


@login_required
@radicador_requerido
def nuevo_ticket(request):
    """Paso 1: registrar una solicitud de soporte técnico, mantenimiento o toma de requerimientos."""
    if request.user.es_cliente and not request.user.empresa_id:
        messages.error(request, "Su usuario no está vinculado a una empresa. Contacte a JANOTEC.")
        return redirect("mis_tickets")
    # 17/12/2026: radicar desde un correo de cliente (buzón del Coordinador TIC): el formulario llega prellenado
    from buzon import views as buzon
    correo_origen = buzon.correo_para_radicar(request.user, request.POST.get("correo") or request.GET.get("correo"))
    iniciales = buzon.iniciales_de(correo_origen, request.GET.get("empresa")) if correo_origen and request.method != "POST" else None
    # 18/12/2026: radicar las novedades de una sede que reportó la central de monitoreo
    from buzon import monitoreo
    novedades_origen = [] if correo_origen else monitoreo.novedades_para_radicar(
        request.user, request.POST.get("novedades") or request.GET.get("novedades"))
    if novedades_origen and request.method != "POST":
        iniciales = monitoreo.iniciales_de(novedades_origen)
    form = RadicacionForm(request.POST or None, request.FILES or None, usuario=request.user, initial=iniciales)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            ticket = form.save(commit=False)
            if form.contacto_es_interno:
                messages.warning(request, "El contacto registrado es del personal JANOTEC: los avisos y la autorización de "
                                          "ingreso no le llegarán al cliente. Corríjalo en «Editar datos».")
            ticket.solicitante = request.user
            ticket.radicado_por = request.user
            ticket.asignar_prioridad_inicial()
            ticket.save()
            for desde, hasta in form.rangos_validos():
                ticket.rangos_no_disponible.create(desde=desde, hasta=hasta)
            if request.user.es_personal and reincidencia.visitas_previas(ticket):
                messages.warning(request, "Esta sede tuvo soporte del mismo sistema en los últimos 30 días: revise el aviso "
                                          "de servicio repetido antes de programar.")
            quien = "" if request.user.es_cliente else f" por {request.user} ({request.user.rol_corto})"
            seg = Seguimiento.objects.create(
                ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.CREACION,
                mensaje=f"Solicitud registrada{quien}.", estado_nuevo=E.GENERADO,
            )
            _guardar_adjuntos(ticket, form.cleaned_data["archivos"], request.user, seg)
        if correo_origen:
            buzon.ticket_creado(correo_origen, ticket, request.user)
        if novedades_origen:
            monitoreo.ticket_creado(novedades_origen, ticket, request.user)
        notificaciones.ticket_creado(ticket)
        messages.success(
            request,
            f"La solicitud ({ticket.get_tipo_display().lower()}) quedó registrada con el número {ticket.radicado}. "
            "El área técnica la recepcionará y la programará en el cronograma; las respuestas llegarán a los correos indicados.",
        )
        return redirect(ticket)
    return render(request, "tickets/cliente_nuevo.html", {"form": form, "correo_origen": correo_origen,
                                                         "novedades_origen": novedades_origen,
                                                         "ids_novedades": ",".join(str(n.pk) for n in novedades_origen)})


@login_required
@cliente_requerido
@require_POST
def responder_cliente(request, radicado):
    """El cliente agrega información o responde en su ticket abierto; se avisa al área técnica."""
    ticket = obtener_ticket(request.user, radicado)
    if not ticket.abierto:
        messages.error(request, "Esta solicitud ya está cerrada. Radique una nueva si lo necesita.")
        return redirect(ticket)
    form = RespuestaClienteForm(request.POST, request.FILES)
    if form.is_valid():
        with transaction.atomic():
            seg = Seguimiento.objects.create(
                ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.COMENTARIO,
                mensaje=form.cleaned_data["mensaje"],
            )
            _guardar_adjuntos(ticket, form.cleaned_data["archivos"], request.user, seg)
            ticket.save(update_fields=["actualizado"])
        notificaciones.respuesta_del_cliente(ticket, seg)
        messages.success(request, "Su mensaje fue enviado al área de soporte.")
    else:
        for errores in form.errors.values():
            for e in errores:
                messages.error(request, e)
    return redirect(ticket)


@login_required
@cliente_requerido
@require_POST
def confirmar_solucion(request, radicado):
    """Tras la visita: el cliente confirma que quedó solucionado (cierra) o pide una nueva visita."""
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado != E.VISITA_EJECUTADA:
        raise Http404
    accion = request.POST.get("accion")
    if accion == "aceptar":
        seg = ticket.cambiar_estado(E.CERRADO, request.user, "El cliente confirmó que la solicitud quedó resuelta.")
        notificaciones.actualizacion_para_cliente(ticket, seg)  # «solucionada y cerrada», con las estrellas
        notificaciones.respuesta_del_cliente(ticket, seg)
        messages.success(request, "Gracias por confirmar. La solicitud quedó cerrada.")
    elif accion == "reabrir":
        motivo = request.POST.get("motivo", "").strip() or "El cliente indica que el problema persiste."
        ticket.cambiar_estado(E.PENDIENTE_VISITA, request.user, motivo)
        notificaciones.respuesta_del_cliente(ticket, ticket.seguimientos.last())
        messages.info(request, "Programaremos una nueva visita; el área técnica continuará con el caso.")
    return redirect(ticket)


@login_required
@cliente_requerido
@require_POST
def calificar(request, radicado):
    """El cliente califica de 1 a 10 la atención de su ticket cerrado (una sola vez)."""
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado != E.CERRADO or ticket.calificacion:
        raise Http404
    form = CalificacionForm(request.POST)
    if form.is_valid():
        from .calificacion import registrar
        registrar(ticket, form.cleaned_data["calificacion"], form.cleaned_data["comentario"], request.user)
        messages.success(request, "¡Gracias por su calificación!")
    else:
        messages.error(request, "Elija de 1 a 10 estrellas.")
    return redirect(ticket)


@login_required
@cliente_requerido
@require_POST
def cancelar(request, radicado):
    """El cliente cancela su solicitud mientras no esté en el cronograma (generada o recepcionada)."""
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado not in (E.GENERADO, E.RECEPCIONADO):
        messages.error(request, "Solo se puede cancelar una solicitud que aún no está en el cronograma.")
        return redirect(ticket)
    ticket.cambiar_estado(E.CANCELADO, request.user, request.POST.get("motivo", "").strip() or "Cancelado por el cliente.")
    messages.info(request, "La solicitud fue cancelada.")
    return redirect(ticket)


@login_required
@require_POST
def eliminar_ticket(request, radicado):
    """Dirección o coordinación eliminan el ticket del todo, con motivo y escribiendo el radicado para confirmar.

    Las reglas (qué lo bloquea en un cliente real, qué se borra y qué registro queda) están en tickets/eliminar.py.
    """
    from . import eliminar

    if not eliminar.puede_eliminar(request.user):
        raise PermissionDenied
    ticket = obtener_ticket(request.user, radicado)
    motivo = " ".join(request.POST.get("motivo", "").split())
    if request.POST.get("confirmar", "").strip().upper() != ticket.radicado:
        messages.error(request, f"Para eliminarlo escriba el radicado {ticket.radicado} tal cual.")
        return redirect(ticket)
    if len(motivo) < 10:
        messages.error(request, "Escriba por qué se elimina el ticket (mínimo 10 caracteres).")
        return redirect(ticket)
    bloqueos = eliminar.bloqueos(ticket)
    if bloqueos:
        messages.error(request, f"No se puede eliminar {ticket.radicado}: " + "; ".join(bloqueos) + ".")
        return redirect(ticket)
    resumen = eliminar.eliminar(ticket, request.user, motivo)
    messages.success(request, f"Ticket eliminado: {resumen}. Queda el registro en Configuración → Historial.")
    return redirect("inicio")


def contexto_eliminar(usuario, ticket):
    """Datos del recuadro «Eliminar ticket» de la ficha: solo para dirección y coordinación."""
    from . import eliminar

    if not eliminar.puede_eliminar(usuario):
        return None
    return {"bloqueos": eliminar.bloqueos(ticket), "prueba": eliminar.es_de_prueba(ticket)}


# ============================================================================
# Detalle (compartido) y descargas
# ============================================================================
@login_required
def ticket_detalle(request, radicado):
    """Ficha del ticket: historial, adjuntos, actas, informe, etapas y las acciones que el rol puede hacer.

    El área comercial, si no gestiona el ticket, trabaja desde su propia vista y se redirige allá.
    """
    cierre.revisar_si_toca()
    ticket = obtener_ticket(request.user, radicado)
    gestiona = gestiona_ticket(request.user, ticket)
    if (request.user.es_comercial or request.user.es_administrativo) and hasattr(ticket, "ficha") and not gestiona:
        return redirect("comercial:detalle", radicado)  # el área comercial trabaja desde su propia vista
    seguimientos = ticket.seguimientos.select_related("autor").prefetch_related("adjuntos")
    adjuntos_inicio = ticket.adjuntos.filter(seguimiento__tipo=Seguimiento.Tipo.CREACION)
    historial = actas_visibles(request.user).filter(empresa=ticket.empresa)
    if ticket.sede_id:
        historial = historial.filter(sede=ticket.sede)
    contexto = {"ticket": ticket, "adjuntos_inicio": adjuntos_inicio, "historial_sede": historial.exclude(ticket=ticket).order_by("-fecha")[:5],
                "actas_ticket": actas_visibles(request.user).filter(ticket=ticket).order_by("-fecha"),
                "puede_acta": _puede_diligenciar_acta(request.user, ticket),
                "es_levantamiento": _es_levantamiento(ticket), "ficha": getattr(ticket, "ficha", None),
                "actividades": ticket.actividades.prefetch_related("encargados").order_by("-fecha"),
                "rangos": ticket.rangos_no_disponible.all(), "etapas": etapas.etapas_cliente(ticket),
                "visitas_previas": reincidencia.visitas_previas(ticket) if request.user.es_personal else [],
                "puede_informe": ticket.estado == E.INFORME and _puede_entregar_informe(request.user, ticket),
                "pasos_tecnica": pasos.calcular(ticket) if request.user.es_personal else None,
                "puede_finalizar": cierre.puede_finalizar(request.user, ticket),
                "acta_bloqueada": not pasos.puede_hacer_visita(ticket)
                and _puede_diligenciar_acta(request.user, ticket, ignorar_pasos=True)}
    if contexto["puede_informe"] or contexto["es_levantamiento"] and _puede_entregar_informe(request.user, ticket):
        from . import informe as inf

        contexto["borrador"] = inf.vigente(ticket)
        contexto["puede_reabrir_informe"] = _puede_reabrir_informe(request.user, contexto["borrador"])
        contexto["tipo_sugerido"] = inf.tipo_sugerido(ticket)
        contexto["es_instalacion"] = inf.es_instalacion(ticket)
        # «Si pasa a Administrativo»: la misma tabla de equipos y materiales del informe, ya llena con sus filas
        contexto["filas_requeridas"] = _filas_para_editar(contexto["borrador"]) if contexto["borrador"] else []
    elif _puede_entregar_informe(request.user, ticket):
        from . import informe as inf

        informe_entregado = inf.vigente(ticket)
        if informe_entregado and (informe_entregado.correccion_de_id or
                                  _puede_corregir_informe_entregado(request.user, ticket, informe_entregado)):
            contexto["informe_entregado"] = informe_entregado
    if contexto["es_levantamiento"]:
        from comercial.forms import InformeForm
        b = contexto.get("borrador")
        # El estudio aprobado llena solo el informe del requerimiento (se puede ajustar antes de enviarlo)
        contexto["form_informe"] = InformeForm(initial={
            "necesidad": ticket.asunto, "solucion": b.conclusiones, "servicios": b.servicios,
            "materiales": b.materiales_para_comercial()} if b and b.aprobado and b.es_estudio else None)
    contexto["puede_vincular"] = _puede_vincular_acta(request.user, ticket)
    pendiente = request.GET.get("vincular", "")
    if contexto["puede_vincular"] and pendiente.isdigit():
        acta = ActaSoporte.objects.select_related("empresa", "sede").filter(numero=pendiente, ticket__isnull=True).first()
        if acta:
            contexto["vincular"] = {"acta": acta, "avisos": diferencias_acta(acta, ticket)}

    if gestiona:
        contexto["seguimientos"] = seguimientos
        contexto["form_gestion"] = GestionForm(ticket=ticket, usuario=request.user)
        contexto["aplazamientos"] = ticket.aplazamientos.select_related("autor")
        if request.user.es_coordinador and ticket.estado in (E.EN_CRONOGRAMA, E.AUTORIZADO):
            contexto["form_aplazar"] = AplazarForm()
        contexto["otros_tickets"] = (
            tickets_visibles(request.user).filter(empresa=ticket.empresa).exclude(pk=ticket.pk)
            .order_by("-creado")[:5]
        )
        contexto["eliminar"] = contexto_eliminar(request.user, ticket)
        return render(request, "tickets/personal_detalle.html", contexto)

    contexto["seguimientos"] = seguimientos.filter(interno=False).exclude(
        tipo__in=[Seguimiento.Tipo.ASIGNACION, Seguimiento.Tipo.PRIORIDAD]
    )
    contexto["form_respuesta"] = RespuestaClienteForm()
    contexto["form_calificacion"] = CalificacionForm()
    contexto["escala_calificacion"] = range(Ticket.ESCALA_CALIFICACION, 0, -1)
    contexto["pasos"] = Ticket.PASOS_CLIENTE
    return render(request, "tickets/cliente_detalle.html", contexto)


@login_required
def descargar_adjunto(request, pk):
    """Los adjuntos nunca se sirven públicamente: se valida el acceso aquí."""
    adjunto = get_object_or_404(Adjunto.objects.select_related("ticket", "seguimiento"), pk=pk)
    obtener_ticket(request.user, adjunto.ticket.radicado)  # 404 si no puede verlo
    if adjunto.interno and not (request.user.es_personal or request.user.ve_comercial):
        raise Http404
    try:
        archivo = adjunto.archivo.open("rb")
    except FileNotFoundError:
        raise Http404("El archivo ya no está disponible.")
    en_linea = request.GET.get("ver") == "1"
    return FileResponse(archivo, as_attachment=not en_linea, filename=adjunto.nombre_original)


# ============================================================================
# Panel del área de soporte
# ============================================================================
@login_required
@personal_requerido
def panel(request):
    """Bandeja del área técnica.

    Sin filtros, el coordinador ve los tickets abiertos y el técnico lo que tiene programado y aún no atiende.
    Al entrar se revisan, si toca, el cierre automático y las alertas de inventario.
    """
    cierre.revisar_si_toca()
    from inventario import alertas
    alertas.revisar_si_toca()
    if request.user.es_supervisor:
        from cronograma import mantenimiento
        mantenimiento.revisar_si_toca()  # avisa a coordinación los mantenimientos que llegan a los 15 días
    todos = tickets_visibles(request.user).filter(area=Ticket.Area.TECNICA)  # la bandeja técnica
    datos = request.GET.copy()
    if not request.GET:
        # El técnico arranca en lo que tiene programado y aún no ha atendido, la próxima visita primero
        datos["estado"] = "abiertos" if request.user.es_supervisor else "por_atender"
    form = FiltroTicketsForm(datos, para_personal=True, supervisor=request.user.es_supervisor)
    qs = _filtrar(todos, form, request.user).select_related("ficha")
    if request.GET.get("aplazados") == "1":
        qs = todos.filter(veces_aplazado__gt=0, estado__in=[E.GENERADO, *Ticket.ESTADOS_PROGRAMABLES]).select_related("ficha")

    orden = request.GET.get("orden") or ("visita" if datos.get("estado") == "por_atender" else "-creado")
    if orden not in ("-creado", "creado", "-actualizado", "prioridad", "visita"):
        orden = "-creado"
    if orden == "prioridad":
        from django.db.models import Case, IntegerField, When
        peso = Case(
            When(prioridad="critica", then=0), When(prioridad="alta", then=1),
            When(prioridad="media", then=2), default=3, output_field=IntegerField(),
        )
        qs = qs.annotate(peso=peso).order_by("peso", "-creado", "-id")  # dentro de cada nivel, el más reciente arriba
    elif orden == "visita":
        from django.db.models import F
        qs = qs.order_by(F("visita_programada").asc(nulls_last=True), "-id")
    else:
        qs = qs.order_by(orden, "-id")

    # Se cuenta sobre los ids: la vista del técnico une sus visitas del cronograma y repetiría tickets al agrupar
    conteo = dict(Ticket.objects.filter(pk__in=todos.values("pk")).values_list("estado").annotate(n=Count("id")))
    hoy = timezone.localdate()
    indicadores = {
        "generados": conteo.get(E.GENERADO, 0),
        "por_programar": conteo.get(E.RECEPCIONADO, 0) + conteo.get(E.PENDIENTE_VISITA, 0),
        "criticos": todos.filter(prioridad__in=["critica", "alta"], estado__in=Ticket.ESTADOS_ABIERTOS).count(),
        "programados": conteo.get(E.EN_CRONOGRAMA, 0) + conteo.get(E.AUTORIZADO, 0),
        "por_atender": sum(conteo.get(e, 0) for e in ESTADOS_POR_ATENDER),
        "hoy": todos.filter(creado__gte=_inicio_del_dia(hoy), creado__lt=_inicio_del_dia(hoy + timedelta(days=1))).count(),
        "abiertos": sum(conteo.get(e, 0) for e in Ticket.ESTADOS_ABIERTOS),
        "aplazados": todos.filter(veces_aplazado__gt=0, estado__in=[E.GENERADO, *Ticket.ESTADOS_PROGRAMABLES]).count(),
    }
    pagina = Paginator(qs, 20).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "tickets/personal_panel.html",
        {"pagina": pagina, "form": form, "ind": indicadores, "orden": orden, "params": params.urlencode(),
         "etiquetas_estado": _etiquetas_estado(request.user, conteo, datos.get("estado", ""), request.GET),
         "filtros_activos": _filtros_activos(form, request.GET),
         "mas_filtros": any(request.GET.get(c) for c in ("tipo", "prioridad", "empresa", "asignado"))},
    )


def _etiquetas_estado(usuario, conteo, actual, get):
    """Las vistas rápidas del panel como etiquetas con su número: un clic filtra (reemplaza la lista de estados)."""
    n = lambda *estados: sum(conteo.get(e, 0) for e in estados)  # noqa: E731
    abiertos = n(*Ticket.ESTADOS_ABIERTOS, E.VISITA_EJECUTADA)
    if usuario.es_supervisor:
        opciones = [("abiertos", "Pendientes", abiertos), ("generado", "Por recepcionar", n(E.GENERADO)),
                    ("por_programar", "Por programar", n(*Ticket.ESTADOS_PROGRAMABLES)),
                    ("por_atender", "En cronograma", n(*ESTADOS_POR_ATENDER)),
                    ("visita_ejecutada", "Visita ejecutada", n(E.VISITA_EJECUTADA)), ("informe", "Informe", n(E.INFORME)),
                    ("cerrado", "Cerrados", n(E.CERRADO)), ("", "Todos", None)]
    else:
        opciones = [("por_atender", "Por atender", n(*ESTADOS_POR_ATENDER)), ("abiertos", "Pendientes", abiertos),
                    ("informe", "Informe", n(E.INFORME)), ("cerrado", "Cerrados", n(E.CERRADO)), ("", "Todos", None)]
    etiquetas = []
    for v, nombre, cantidad in opciones:
        params = get.copy()  # conserva la búsqueda y los demás filtros
        params.pop("page", None)
        params.pop("aplazados", None)
        params["estado"] = v
        etiquetas.append({"valor": v, "nombre": nombre, "n": cantidad, "activa": v == actual, "url": "?" + params.urlencode()})
    return etiquetas


def _filtros_activos(form, get):
    """Los filtros elegidos (fuera del estado) como etiquetas con su «×» para quitarlos."""
    activos = []
    if not form.is_valid():
        return activos
    for campo in ("q", "tipo", "prioridad", "empresa", "asignado"):
        valor = form.cleaned_data.get(campo)
        if not valor:
            continue
        if campo == "q":
            texto = f"«{valor}»"
        elif campo == "empresa":
            texto = str(valor)
        else:
            texto = dict(form.fields[campo].choices).get(get.get(campo), get.get(campo))
        quitar = get.copy()
        quitar.pop(campo, None)
        quitar.pop("page", None)
        activos.append({"texto": texto, "quitar": quitar.urlencode()})
    return activos


@login_required
@require_POST
def gestionar(request, radicado):
    """Coordinación o el técnico encargado gestionan el ticket en un solo envío: responsable, prioridad, estado
    y mensaje (visible al cliente o nota interna), con sus notificaciones.

    Si el ticket pasa al área comercial se crea su ficha y el informe del requerimiento. Al cerrar se avisa si quedó
    material sin cuadrar, sin bloquear el cierre.
    """
    ticket = obtener_ticket(request.user, radicado)
    if not gestiona_ticket(request.user, ticket):
        raise PermissionDenied
    form = GestionForm(request.POST, request.FILES, ticket=ticket, usuario=request.user)
    if not form.is_valid():
        for campo, errores in form.errors.items():
            for e in errores:
                messages.error(request, e)
        return redirect(ticket)

    d = form.cleaned_data
    d.setdefault("asignado_a", ticket.asignado_a)  # campos que solo trae el formulario del supervisor
    d.setdefault("prioridad", ticket.prioridad)
    interno = d["visibilidad"] == "interno"
    mensaje = (d["mensaje"] or "").strip()
    seg_visible = None
    cambio_asignacion = False

    with transaction.atomic():
        # 1) Responsable
        if d["asignado_a"] != ticket.asignado_a:
            ticket.asignado_a = d["asignado_a"]
            cambio_asignacion = d["asignado_a"] is not None
            ticket.save(update_fields=["asignado_a", "actualizado"])
            Seguimiento.objects.create(
                ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.ASIGNACION, interno=True,
                mensaje=f"Asignado a {d['asignado_a']}." if d["asignado_a"] else "Se quitó el responsable.",
            )

        # 2) Prioridad
        if d["prioridad"] != ticket.prioridad:
            anterior = ticket.get_prioridad_display()
            ticket.prioridad = d["prioridad"]
            ticket.save(update_fields=["prioridad", "actualizado"])
            Seguimiento.objects.create(
                ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.PRIORIDAD, interno=True,
                mensaje=f"Prioridad: {anterior} → {ticket.get_prioridad_display()}.",
            )

        # 3) Estado (el mensaje acompaña al cambio de estado)
        seg_estado = None
        traspaso = d["estado"] == E.EN_PROCESO and ticket.estado != E.EN_PROCESO and ticket.area == Ticket.Area.TECNICA
        if traspaso:
            # Pasa al área comercial de verdad: ficha comercial e informe del requerimiento con lo que escribió
            from comercial.servicios import pasar_a_propuesta
            pasar_a_propuesta(ticket, request.user, mensaje or ticket.descripcion)
            messages.info(request, f"{ticket.radicado} pasó al área Administrativa para la propuesta.")
        elif d["estado"] != ticket.estado:
            seg_estado = ticket.cambiar_estado(
                d["estado"], request.user, mensaje if not interno else "", interno=False
            )
            if not interno:
                seg_visible = seg_estado

        # 4) Mensaje suelto (sin cambio de estado) o nota interna
        seg_mensaje = None
        if mensaje and (interno or seg_estado is None) and not traspaso:  # en el traspaso el texto va al informe
            seg_mensaje = Seguimiento.objects.create(
                ticket=ticket, autor=request.user, mensaje=mensaje, interno=interno,
                tipo=Seguimiento.Tipo.NOTA_INTERNA if interno else Seguimiento.Tipo.COMENTARIO,
            )
            if not interno:
                seg_visible = seg_mensaje

        destino_adjuntos = seg_mensaje or seg_estado
        if d["archivos"]:
            if destino_adjuntos is None:
                destino_adjuntos = Seguimiento.objects.create(
                    ticket=ticket, autor=request.user, interno=interno,
                    tipo=Seguimiento.Tipo.NOTA_INTERNA if interno else Seguimiento.Tipo.COMENTARIO,
                    mensaje="Adjuntó archivos.",
                )
                if not interno:
                    seg_visible = destino_adjuntos
            _guardar_adjuntos(ticket, d["archivos"], request.user, destino_adjuntos)


    if cambio_asignacion:
        notificaciones.asignacion(ticket, request.user, mensaje)
    else:
        notificaciones.mensaje_en_ticket(ticket, seg_mensaje or (seg_estado if mensaje else None))
    notificaciones.actualizacion_para_cliente(ticket, seg_visible)
    messages.success(request, "Ticket actualizado.")
    if ticket.estado == E.CERRADO:
        from inventario.solicitudes import resumen_pendiente
        pendiente = resumen_pendiente(ticket)
        if pendiente:  # no se bloquea el cierre, pero el material no se puede perder de vista
            messages.warning(request, f"Atención: quedó material sin cuadrar en {ticket.radicado}: {pendiente}. El técnico debe "
                                      "descontarlo en el acta de servicio o devolverlo a bodega indicando este ticket.")
    if traspaso and not tickets_visibles(request.user).filter(pk=ticket.pk).exists():
        return redirect("panel")  # pasó al área comercial: el coordinador técnico ya no lo ve en su área
    return redirect(ticket)


@login_required
@require_POST
def finalizar_sin_propuesta(request, radicado):
    """Coordinación técnica cierra y finaliza el ticket sin propuesta: el área técnica se encargó de todo."""
    ticket = obtener_ticket(request.user, radicado)
    if not cierre.puede_finalizar(request.user, ticket):
        raise PermissionDenied
    motivo = " ".join(request.POST.get("motivo", "").split())
    if len(motivo) < cierre.MINIMO_MOTIVO:
        messages.error(request, f"Escriba qué hizo el área técnica o por qué no hace falta propuesta (mínimo "
                                f"{cierre.MINIMO_MOTIVO} caracteres): queda en el historial.")
        return redirect(f"{ticket.get_absolute_url()}#cerrar-finalizar")
    cierre.finalizar_sin_propuesta(ticket, request.user, motivo, avisar_cliente=bool(request.POST.get("avisar_cliente")))
    messages.success(request, f"{ticket.radicado} quedó cerrado y finalizado por el área técnica, sin propuesta.")
    from inventario.solicitudes import resumen_pendiente
    pendiente = resumen_pendiente(ticket)
    if pendiente:
        messages.warning(request, f"Atención: quedó material sin cuadrar en {ticket.radicado}: {pendiente}. El técnico debe "
                                  "descontarlo en el acta de servicio o devolverlo a bodega indicando este ticket.")
    return redirect(ticket)


@login_required
@supervisor_requerido
def reportes(request):
    """Antes «Indicadores de gestión»: ahora es la pestaña Técnica del Centro de indicadores (con el mismo periodo)."""
    consulta = request.GET.copy()
    consulta["pestana"] = "tecnica"
    return redirect(reverse("indicadores_centro") + "?" + consulta.urlencode())


# ============================================================================
# Historial de servicio (actas de soporte en campo)
# ============================================================================
@login_required
def actas_lista(request):
    """Consulta de actas de soporte con filtros (texto, número, cliente, sede, sistema, resultado y año)."""
    base = actas_visibles(request.user)
    form = FiltroActasForm(request.GET or None, actas=base, mostrar_empresa=request.user.es_personal)
    qs = base
    if form.is_valid():
        d = form.cleaned_data
        if d.get("q"):
            q = d["q"].strip()
            filtro = (Q(diagnostico__icontains=q) | Q(observaciones__icontains=q) | Q(sede_texto__icontains=q)
                      | Q(tecnico_texto__icontains=q) | Q(equipos__equipo__icontains=q) | Q(equipos__serial__icontains=q))
            if q.isdigit():
                filtro |= Q(numero=int(q))
            qs = qs.filter(filtro).distinct()
        if d.get("empresa"):
            qs = qs.filter(empresa=d["empresa"])
        if d.get("sede"):
            qs = qs.filter(sede=d["sede"])
        if d.get("sistema"):
            qs = qs.filter(sistema=d["sistema"])
        if d.get("resultado"):
            qs = qs.filter(resultado=d["resultado"])
        if d.get("anio"):
            anio = int(d["anio"])
            qs = qs.filter(fecha__gte=_inicio_del_dia(date(anio, 1, 1)), fecha__lt=_inicio_del_dia(date(anio + 1, 1, 1)))
    resumen = {
        "total": qs.count(),
        "sedes": qs.exclude(sede=None).values("sede").distinct().count(),
        "pendientes": qs.exclude(resultado=ActaSoporte.Resultado.SOLUCIONADO).count(),
    }
    pagina = Paginator(qs.order_by("-fecha"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "tickets/actas_lista.html",
                  {"pagina": pagina, "form": form, "resumen": resumen, "params": params.urlencode()})


@login_required
def acta_detalle(request, numero):
    """Detalle del acta: equipos, evidencias, material del inventario descontado y otras actas de la misma sede."""
    acta = get_object_or_404(actas_visibles(request.user).prefetch_related("equipos"), numero=numero)
    anteriores = actas_visibles(request.user).filter(empresa=acta.empresa).exclude(pk=acta.pk)
    anteriores = anteriores.filter(sede=acta.sede) if acta.sede_id else anteriores.filter(sede_texto=acta.sede_texto)
    from inventario.models import MovimientoActivo, MovimientoInsumo
    from .forms import EvidenciasActaForm
    return render(request, "tickets/acta_detalle.html", {
        "acta": acta, "anteriores": anteriores.order_by("-fecha")[:6],
        "evidencias": acta.evidencias.select_related("subido_por"),
        "form_evidencias": EvidenciasActaForm() if _puede_subir_evidencias(request.user, acta) else None,
        "material_activos": MovimientoActivo.objects.filter(acta=acta).select_related("activo"),
        "material_insumos": MovimientoInsumo.objects.filter(acta=acta).select_related("insumo"),
        "reservados": acta.reservados.all() if request.user.es_personal else [],
        "revision": _revision_para_ver(acta) if request.user.es_personal else None,
    })


def _revision_para_ver(acta):
    """La revisión automática del acta con cada alerta junto a su equipo (para corregirlo ahí mismo)."""
    r = acta.revision or {}
    if not r:
        return None
    equipos = list(acta.equipos.order_by("id"))
    alertas = []
    for a in r.get("alertas", []):
        i = a.get("equipo")
        alertas.append({"texto": a.get("texto", ""), "equipo": equipos[i - 1] if isinstance(i, int) and 0 < i <= len(equipos) else None})
    return {**r, "alertas_ver": alertas}


@login_required
@require_POST
def acta_revision(request, numero):
    """Acciones de la revisión del acta: corregir un equipo, marcar revisada, volver al texto del técnico, revisar de nuevo."""
    from . import revision_acta

    if not request.user.es_personal:
        raise PermissionDenied
    acta = get_object_or_404(actas_visibles(request.user), numero=numero)
    accion = request.POST.get("accion")
    if accion == "equipo":
        equipo = get_object_or_404(acta.equipos, pk=request.POST.get("equipo"))
        equipo.equipo = (request.POST.get("nombre") or equipo.equipo).strip()[:200]
        equipo.cantidad = (request.POST.get("cantidad") or "").strip()[:20]
        equipo.observaciones = (request.POST.get("observaciones") or "").strip()
        equipo.save(update_fields=["equipo", "cantidad", "observaciones"])
        r = acta.revision or {}
        r["alertas"] = [a for a in r.get("alertas", []) if a.get("equipo") != list(acta.equipos.order_by("id")).index(equipo) + 1]
        if not r["alertas"]:
            r["estado"] = "revisada"
        acta.revision = r
        acta.save(update_fields=["revision"])
        messages.success(request, f"Equipo «{equipo.equipo}» corregido.")
    elif accion == "revisada":
        acta.revision = {**(acta.revision or {}), "estado": "revisada", "revisada_por": request.user.pk,
                         "revisada_en": timezone.now().isoformat()}
        acta.save(update_fields=["revision"])
        messages.success(request, f"Revisión del acta N.º {acta.numero} marcada como hecha.")
    elif accion == "restaurar":
        revision_acta.restaurar(acta)
        messages.info(request, "Se volvió al texto que escribió el técnico.")
    elif accion == "de_nuevo":
        r = revision_acta.revisar(acta, request.user)
        messages.info(request, f"Acta revisada de nuevo: {len(r['cambios'])} corrección(es) y {len(r['alertas'])} punto(s) por revisar.")
    return redirect(f"{acta.get_absolute_url()}#revision")


@login_required
def acta_pdf(request, numero):
    """El acta en PDF con el membrete de JANOTEC (tickets/acta_pdf.py): igual desde el celular o el computador."""
    from . import acta_pdf as generador

    acta = get_object_or_404(actas_visibles(request.user).prefetch_related("equipos__fotos", "firmas", "evidencias"),
                             numero=numero)
    nombre, contenido = generador.pdf(acta)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = f'inline; filename="{nombre}"'
    return respuesta


def _puede_subir_evidencias(usuario, acta):
    """Coordinación o el técnico que firmó el acta pueden agregarle evidencias."""
    return usuario.es_supervisor or (acta.tecnico_id is not None and acta.tecnico_id == usuario.pk)


@login_required
@require_POST
def acta_evidencias(request, numero):
    """El técnico del acta (o coordinación) agrega evidencias que no alcanzó a subir en el sitio."""
    from .forms import EvidenciasActaForm

    acta = get_object_or_404(actas_visibles(request.user), numero=numero)
    if not _puede_subir_evidencias(request.user, acta):
        raise PermissionDenied
    form = EvidenciasActaForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, " ".join(e for errores in form.errors.values() for e in errores))
        return redirect(reverse("acta_detalle", args=[acta.numero]) + "#evidencias")
    for archivo in form.cleaned_data["archivos"]:
        EvidenciaActa.objects.create(acta=acta, etapa=form.cleaned_data["etapa"], archivo=archivo,
                                     nombre_original=archivo.name[:255], subido_por=request.user)
    if acta.ticket_id:
        Seguimiento.objects.create(ticket=acta.ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                                   mensaje=f"Agregó {len(form.cleaned_data['archivos'])} evidencia(s) al acta N° {acta.numero}.")
    messages.success(request, "Evidencias agregadas al acta.")
    return redirect(reverse("acta_detalle", args=[acta.numero]) + "#evidencias")


# ============================================================================
# Acta de soporte diligenciada en la plataforma (reemplaza el acta en papel/SafetyTrack)
# ============================================================================
def _es_levantamiento(ticket):
    """Ticket del área comercial que está en el área técnica solo para una visita de levantamiento."""
    ficha = getattr(ticket, "ficha", None)
    return bool(ficha and ficha.etapa == "levantamiento" and ticket.area == Ticket.Area.TECNICA)


def _puede_diligenciar_acta(usuario, ticket, ignorar_pasos=False):
    """Los técnicos del ticket (o el área técnica) desde que se recepciona hasta que se cierra.

    Paso a paso: se habilita cuando el ticket tiene técnico y la visita está programada (o coordinación omitió esos pasos).
    """
    if not ignorar_pasos and not pasos.puede_hacer_visita(ticket):
        return False
    en_atencion = ticket.estado in Ticket.ESTADOS_EN_ATENCION or (
        ticket.area == Ticket.Area.TECNICA and ticket.abierto and ticket.estado != E.GENERADO)
    if not (usuario.es_personal and en_atencion):
        return False
    if usuario.es_supervisor or ticket.asignado_a_id == usuario.pk:
        return True
    return ticket.actividades.filter(encargados=usuario).exists()


def _puede_vincular_acta(usuario, ticket):
    """Coordinación o el técnico encargado del ticket pueden vincularle un acta ya registrada."""
    return usuario.es_supervisor or (usuario.es_personal and ticket.asignado_a_id == usuario.pk)


def diferencias_acta(acta, ticket):
    """Lo que no coincide entre el acta y el ticket (se advierte antes de vincular)."""
    avisos = []
    if acta.empresa_id != ticket.empresa_id:
        avisos.append(f"El acta es de «{acta.empresa}» y el ticket de «{ticket.empresa}».")
    elif acta.sede_id and ticket.sede_id and acta.sede_id != ticket.sede_id:
        avisos.append(f"El acta es de la sede «{acta.sede}» y el ticket de «{ticket.sede}».")
    if timezone.localtime(acta.fecha).date() < timezone.localtime(ticket.creado).date():
        avisos.append(f"El acta es del {timezone.localtime(acta.fecha):%d/%m/%Y}, antes de que se radicara el ticket "
                      f"({timezone.localtime(ticket.creado):%d/%m/%Y}).")
    return avisos


@login_required
@personal_requerido
@require_POST
def vincular_acta(request, radicado):
    """Asocia al ticket un acta que ya existe (p. ej. una histórica de SafetyTrack). No cambia el estado del ticket."""
    ticket = obtener_ticket(request.user, radicado)
    if not _puede_vincular_acta(request.user, ticket):
        raise PermissionDenied
    volver = reverse("ticket_detalle", args=[ticket.radicado])
    pdf = request.FILES.get("pdf_safetytrack")
    if pdf:  # 23/12/2026: el acta de SafetyTrack en PDF se convierte en el acta de la plataforma, sin transcribir
        from .acta_safetytrack import ActaIlegible, crear
        try:
            acta, avisos = crear(ticket, pdf, request.user)
        except (ActaIlegible, ValueError) as e:
            messages.error(request, str(e))
            return redirect(volver + "#actas")
        from .models import FotoEquipo
        messages.success(request, f"Acta {acta.numero} de SafetyTrack cargada en {ticket.radicado}: {acta.equipos.count()} "
                                  f"equipo(s), {FotoEquipo.objects.filter(equipo__acta=acta).count()} foto(s) de equipos, "
                                  f"{acta.firmas.count()} firma(s) y {acta.evidencias.count()} evidencia(s).")
        for aviso in avisos:
            messages.warning(request, aviso)
        return redirect(volver + "#actas")
    numero = request.POST.get("numero", "").strip()
    acta = ActaSoporte.objects.select_related("empresa", "sede", "ticket").filter(numero=numero).first() if numero.isdigit() else None
    if acta is None:
        messages.error(request, f"No existe el acta N.º {numero or '—'}.")
        return redirect(volver + "#actas")
    if acta.ticket_id == ticket.pk:
        messages.info(request, f"El acta {acta.numero} ya está vinculada a este ticket.")
        return redirect(volver + "#actas")
    if acta.ticket_id:
        messages.error(request, f"El acta {acta.numero} ya está vinculada a {acta.ticket.radicado}.")
        return redirect(volver + "#actas")
    avisos = diferencias_acta(acta, ticket)
    if avisos and request.POST.get("confirmar") != "1":
        return redirect(f"{volver}?vincular={acta.numero}#actas")  # se muestra lo que no coincide y se pide confirmar
    acta.ticket = ticket
    acta.save(update_fields=["ticket"])
    Seguimiento.objects.create(
        ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
        mensaje=f"Se vinculó el acta N.º {acta.numero} ({acta.get_origen_display()}, {timezone.localtime(acta.fecha):%d/%m/%Y}, "
                f"{acta.tecnico_texto}) a este ticket." + (" Diferencias confirmadas: " + " ".join(avisos) if avisos else ""))
    ticket.save(update_fields=["actualizado"])
    messages.success(request, f"Acta {acta.numero} vinculada a {ticket.radicado}.")
    return redirect(volver + "#actas")


@login_required
@supervisor_requerido
@require_POST
def desvincular_acta(request, radicado, numero):
    """Solo las actas que se vincularon (históricas): las diligenciadas en el ticket no se desvinculan."""
    ticket = obtener_ticket(request.user, radicado)
    acta = get_object_or_404(ActaSoporte, numero=numero, ticket=ticket, origen=ActaSoporte.Origen.SAFETYTRACK)
    acta.ticket = None
    acta.save(update_fields=["ticket"])
    Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                               mensaje=f"Se desvinculó el acta N.º {acta.numero} de este ticket.")
    messages.info(request, f"Acta {acta.numero} desvinculada de {ticket.radicado}.")
    return redirect(reverse("ticket_detalle", args=[ticket.radicado]) + "#actas")


def _volver(request, ticket):
    """Regresa a la página desde donde se hizo la acción (ticket, ficha comercial o solicitud), si es del sitio."""
    destino = request.POST.get("volver", "")
    if destino and url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}):
        return redirect(destino)
    return redirect(ticket)


def _ticket_para_devolucion(usuario, radicado):
    """El ticket si el usuario lo ve; bodega no ve los tickets sino sus solicitudes de material, así que también
    los que tienen material pedido."""
    try:
        return obtener_ticket(usuario, radicado)
    except Http404:
        if not usuario.es_bodega:
            raise
    return get_object_or_404(Ticket.objects.filter(solicitudes_material__isnull=False).distinct(), radicado=radicado)


@login_required
@require_POST
def devolver_ticket(request, radicado):
    """Devolver el ticket al área anterior porque falta algo por añadir, corregir o solucionar (motivo obligatorio)."""
    from . import devoluciones

    if not request.user.es_interno:
        raise PermissionDenied
    ticket = _ticket_para_devolucion(request.user, radicado)
    try:
        dev = devoluciones.devolver(ticket, request.user, request.POST.get("tramo", ""), request.POST.get("motivo", ""))
    except ValidationError as e:
        messages.error(request, " ".join(e.messages))
        return _volver(request, ticket)
    messages.success(request, f"{ticket.radicado} se devolvió {devoluciones.INFO[dev.tramo]['a']} con el motivo. "
                              "Le avisamos por correo; cuando lo corrijan vuelve a usted.")
    # Ya no está en su área (puede que ni lo vea): vuelve a su inicio
    return redirect("inicio")


@login_required
@require_POST
def resolver_devolucion(request, pk):
    """«Listo, corregido»: el ticket vuelve al área que lo devolvió, al punto exacto donde estaba."""
    from . import devoluciones
    from .models import Devolucion

    dev = get_object_or_404(Devolucion.objects.select_related("ticket"), pk=pk)
    _ticket_para_devolucion(request.user, dev.ticket.radicado)  # que lo pueda ver
    try:
        devoluciones.resolver(dev, request.user, request.POST.get("nota", ""))
    except ValidationError as e:
        messages.error(request, " ".join(e.messages))
        return _volver(request, dev.ticket)
    messages.success(request, f"Listo: {dev.ticket.radicado} volvió a {devoluciones.INFO[dev.tramo]['de'].lower()} "
                              "y le avisamos a quien lo devolvió.")
    return _volver(request, dev.ticket)


@login_required
@require_POST
def mejorar_redaccion(request):
    """Botón «Mejorar redacción» (acta y cualquier texto largo del personal): el texto reescrito por Claude (JSON).

    Quien escribe ve la propuesta y decide si la usa; aquí no se guarda nada. Cada persona tiene un cupo diario
    (redaccion.MEJORAS_POR_DIA) para que el saldo prepagado no se acabe en un día.
    """
    from django.http import JsonResponse

    from . import redaccion

    if not request.user.es_interno:
        raise PermissionDenied
    if redaccion.ia_disponible() and (request.POST.get("texto") or "").strip() and not redaccion.gastar_cupo(request.user):
        return JsonResponse({"error": f"Ya usó las {redaccion.MEJORAS_POR_DIA} mejoras de hoy. Mañana tiene más; "
                                      "mientras tanto use «Revisar ortografía» (gratis)."}, status=400)
    try:
        texto = redaccion.mejorar(request.POST.get("texto", ""), request.POST.get("tipo", ""),
                                  request.POST.get("campo", ""), request.POST.get("pagina", ""),
                                  contexto_acta=request.POST.get("contexto_acta", ""))
    except redaccion.RedaccionNoDisponible as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"texto": texto})


@login_required
@require_POST
def revisar_ortografia(request):
    """Botón «Revisar ortografía» (gratuito, LanguageTool) para el personal: devuelve errores y sugerencias (JSON)."""
    from django.http import JsonResponse

    from . import redaccion

    if not request.user.es_interno:
        raise PermissionDenied

    try:
        errores = redaccion.revisar_ortografia(request.POST.get("texto", ""))
    except redaccion.RedaccionNoDisponible as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"errores": errores})


@login_required
@personal_requerido
def acta_nueva(request, radicado):
    """Diligenciar el acta de la visita del ticket. Paso a paso: solo cuando el ticket tiene técnico y la visita
    está en el cronograma, salvo que coordinación haya omitido esos pasos.
    """
    if request.method == "POST" and request.headers.get("X-Janotec-Envio"):
        return _sincronizar_acta(request, radicado)
    ticket = obtener_ticket(request.user, radicado)
    if not _puede_diligenciar_acta(request.user, ticket):
        if _puede_diligenciar_acta(request.user, ticket, ignorar_pasos=True):
            messages.error(request, "Paso a paso: el acta se habilita cuando el ticket tiene técnico y la visita está "
                                    "programada en el cronograma (o coordinación omite esos pasos con su motivo).")
        else:
            messages.error(request, "El acta la diligencia el encargado del ticket mientras está en atención.")
        return redirect(ticket)
    return _diligenciar_acta(request, ticket.empresa, ticket.sede, ticket)


@transaction.atomic
def _sincronizar_acta(request, radicado):
    try:
        envio = UUID(request.headers["X-Janotec-Envio"])
    except ValueError:
        return JsonResponse({"error": "El identificador del envío no es válido."}, status=400)
    if request.session.get("actuar_como_original"):
        return JsonResponse({"error": "Abra su cuenta para sincronizar esta acta."}, status=403)
    if request.headers.get("X-Janotec-Usuario") != str(request.user.pk):
        return JsonResponse({"error": "Abra la cuenta que preparó el acta."}, status=403)
    # Serializa los reintentos de la misma cuenta, incluso si llegan para distintos tickets.
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    acta = ActaSoporte.objects.filter(envio_campo=envio).select_related("ticket").first()
    if acta:
        if acta.tecnico_id == request.user.pk and acta.ticket and acta.ticket.radicado == radicado:
            return JsonResponse({"numero": acta.numero, "url": acta.get_absolute_url()})
        return JsonResponse({"error": "El identificador pertenece a otro envío."}, status=409)
    ticket = Ticket.objects.select_for_update().filter(radicado=radicado).first()
    if not ticket or not _puede_diligenciar_acta(request.user, ticket):
        return JsonResponse({"error": "La visita cambió. Revise la asignación y el estado del ticket."}, status=409)
    if request.headers.get("X-Janotec-Visita") != _version_visita(ticket):
        return JsonResponse({"error": "Los datos de la visita cambiaron. Abra el acta con conexión y revísela antes de enviarla."}, status=409)
    try:
        return _diligenciar_acta(request, ticket.empresa, ticket.sede, ticket, envio_campo=envio)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=422)


def _version_visita(ticket):
    actividades = list(ticket.actividades.order_by("pk").values_list("pk", "actualizado"))
    datos = (ticket.pk, ticket.empresa_id, ticket.sede_id, ticket.estado, ticket.asignado_a_id,
             ticket.actualizado, actividades)
    return sha256(repr(datos).encode()).hexdigest()


@login_required
@personal_requerido
def acta_sin_programar(request):
    """Acta de un trabajo que no estaba en el cronograma (p. ej. en otra visita el cliente pide un trabajo pequeño
    y se resuelve en el momento). Primero se elige el cliente y la sede; el acta queda sin ticket."""
    empresas = Empresa.objects.filter(activa=True).order_by("razon_social")
    empresa = sede = None
    if request.GET.get("empresa", "").isdigit():
        empresa = empresas.filter(pk=request.GET["empresa"]).first()
    if empresa and request.GET.get("sede", "").isdigit():
        sede = empresa.sedes.filter(pk=request.GET["sede"], activa=True).first()
    if empresa and (sede or request.GET.get("sede") == "0"):
        return _diligenciar_acta(request, empresa, sede)
    return render(request, "tickets/acta_elegir_cliente.html", {
        "empresas": empresas, "empresa": empresa,
        "sedes": empresa.sedes.filter(activa=True).order_by("nombre") if empresa else [],
    })


def _diligenciar_acta(request, empresa, sede, ticket=None, envio_campo=None):
    """Formulario del acta de soporte, con o sin ticket (trabajo no programado).

    Al guardar registra el acta con sus equipos (intervenidos, utilizados, retirados y requeridos), descuenta el material del
    inventario en poder del técnico, avanza el ticket (solucionado, pendiente de nueva visita o informe; en un
    levantamiento vuelve al área comercial) y notifica al cliente y a soporte.
    """
    if request.method == "POST":
        form = ActaForm(request.POST, request.FILES)
        equipos = EquipoActaFormSet(request.POST, request.FILES, prefix="equipos")
        # Sin la lista de utilizados en el envío (formulario anterior) no hay filas que guardar
        utilizados = (EquipoActaFormSet(request.POST, request.FILES, prefix="utilizados", form_kwargs={"clase": "utilizado"})
                      if "utilizados-TOTAL_FORMS" in request.POST else EquipoActaFormSet(prefix="utilizados", form_kwargs={"clase": "utilizado"}))
        retirados = (EquipoActaFormSet(request.POST, request.FILES, prefix="retirados", form_kwargs={"clase": "retirado"})
                     if "retirados-TOTAL_FORMS" in request.POST else EquipoActaFormSet(prefix="retirados", form_kwargs={"clase": "retirado"}))
        requeridos = (EquipoActaFormSet(request.POST, request.FILES, prefix="requeridos", form_kwargs={"clase": "requerido"})
                      if "requeridos-TOTAL_FORMS" in request.POST else EquipoActaFormSet(prefix="requeridos", form_kwargs={"clase": "requerido"}))
        existentes = (EquipoActaFormSet(request.POST, request.FILES, prefix="existentes", form_kwargs={"clase": "existente"})
                      if "existentes-TOTAL_FORMS" in request.POST else EquipoActaFormSet(prefix="existentes", form_kwargs={"clase": "existente"}))
    elif ticket is None:
        correos = [c for c in (empresa.email_contacto, settings.NOTIFICAR_SOPORTE_EMAIL) if c]
        form = ActaForm(initial={
            "ciudad": (sede.ciudad if sede and sede.ciudad else empresa.ciudad), "actividad": ["Soporte"],
            "cargo_tecnico": request.user.cargo, "copia_correo": " ; ".join(dict.fromkeys(correos)),
        })
        equipos = EquipoActaFormSet(prefix="equipos")
        utilizados = EquipoActaFormSet(prefix="utilizados", form_kwargs={"clase": "utilizado"})
        retirados = EquipoActaFormSet(prefix="retirados", form_kwargs={"clase": "retirado"})
        requeridos = EquipoActaFormSet(prefix="requeridos", form_kwargs={"clase": "requerido"})
        existentes = EquipoActaFormSet(prefix="existentes", form_kwargs={"clase": "existente"})
    else:
        correos = ticket.correos_respuesta + ([settings.NOTIFICAR_SOPORTE_EMAIL] if settings.NOTIFICAR_SOPORTE_EMAIL else [])
        form = ActaForm(initial={
            "ciudad": (ticket.sede.ciudad if ticket.sede and ticket.sede.ciudad else ticket.empresa.ciudad),
            "actividad": ["Instalación"] if ticket.categoria.nombre.startswith("Instalación") else ["Soporte"],
            "sistema": reincidencia.SISTEMA_POR_SERVICIO.get(ticket.categoria.nombre, "CCTV"),
            "diagnostico": ticket.falla_display,
            "recibio": ticket.contacto_nombre,
            "cargo_tecnico": request.user.cargo,
            "copia_correo": " ; ".join(dict.fromkeys(correos)),  # sin repetir (el del ticket puede ser el de soporte)
            "marcar_resuelto": True,
        })
        equipos = EquipoActaFormSet(prefix="equipos")
        utilizados = EquipoActaFormSet(prefix="utilizados", form_kwargs={"clase": "utilizado"})
        retirados = EquipoActaFormSet(prefix="retirados", form_kwargs={"clase": "retirado"})
        requeridos = EquipoActaFormSet(prefix="requeridos", form_kwargs={"clase": "requerido"})
        existentes = EquipoActaFormSet(prefix="existentes", form_kwargs={"clase": "existente"})
    if ticket is None:
        del form.fields["marcar_resuelto"]  # sin ticket no hay visita que avanzar

    # Material del inventario en poder del técnico: lo que marque se descuenta con el acta
    from inventario import servicios as inventario
    mat_activos, mat_insumos = inventario.en_poder_de(request.user)
    material_errores, usar_activos, usar_insumos, usados = [], [], [], {}
    if request.method == "POST":
        elegidos = set(request.POST.getlist("usar_activo"))
        usar_activos = [a for a in mat_activos if str(a.pk) in elegidos]
        if envio_campo:
            ids_insumos = {f"usar_insumo_{insumo.pk}" for insumo, _ in mat_insumos}
            faltan_insumos = any(
                nombre.startswith("usar_insumo_") and nombre not in ids_insumos and valor.strip()
                for nombre, valor in request.POST.items()
            )
            if len(usar_activos) != len(elegidos) or faltan_insumos:
                material_errores.append("Cambió el material disponible. Revise los equipos e insumos utilizados.")
        for insumo, tiene in mat_insumos:
            texto = request.POST.get(f"usar_insumo_{insumo.pk}", "").replace(",", ".").strip()
            if not texto:
                continue
            usados[insumo.pk] = texto
            try:
                cantidad = Decimal(texto)
            except InvalidOperation:
                cantidad = Decimal(-1)
            if not cantidad.is_finite() or cantidad < 0 or cantidad > tiene:
                material_errores.append(f"{insumo.codigo}: tiene {tiene.normalize():f} y escribió {texto}.")
            elif cantidad > 0:
                usar_insumos.append((insumo, cantidad))
    else:
        elegidos = {str(a.pk) for a in mat_activos if ticket and a.ticket_destino_id == ticket.pk}

    # Instalación con propuesta aprobada: el técnico dice qué se usó realmente y qué sobró
    from . import material_propuesta
    propuesta = material_propuesta.de_la_propuesta(ticket)
    if request.method == "POST":
        propuesta, errores_propuesta = material_propuesta.leer(request.POST, propuesta)
        material_errores += errores_propuesta
    else:
        propuesta = material_propuesta.iniciales(propuesta)

    if (request.method == "POST" and form.is_valid() and equipos.is_valid()
            and (not utilizados.is_bound or utilizados.is_valid()) and (not retirados.is_bound or retirados.is_valid())
            and (not requeridos.is_bound or requeridos.is_valid())
            and (not existentes.is_bound or existentes.is_valid()) and not material_errores):
        d = form.cleaned_data
        with transaction.atomic():
            acta = ActaSoporte.objects.create(
                numero=ActaSoporte.siguiente_numero(), fecha=timezone.now(), origen=ActaSoporte.Origen.PLATAFORMA,
                ticket=ticket, empresa=empresa, sede=sede, sede_texto=str(sede) if sede else "", ciudad=d["ciudad"],
                envio_campo=envio_campo,
                tecnico=request.user, tecnico_texto=request.user.get_full_name() or request.user.username,
                actividad=" , ".join(d["actividad"]), sistema=d["sistema"], modalidad=d["modalidad"],
                diagnostico=d["diagnostico"], resultado=d["resultado"], observaciones=d["observaciones"],
                recibio=d["recibio"], cargo_recibio=d["cargo_recibio"], copia_correo=d["copia_correo"],
                latitud=d.get("latitud"), longitud=d.get("longitud"),
            )
            # «Se retiró» dentro de los intervenidos: queda como equipo retirado (y si es de JANOTEC vuelve a bodega)
            filas = [(f, EquipoActa.Clase.RETIRADO if f.has_changed() and f.es_retiro else EquipoActa.Clase.INTERVENIDO)
                     for f in equipos]
            if utilizados.is_bound:
                filas += [(f, EquipoActa.Clase.UTILIZADO) for f in utilizados]
            if retirados.is_bound:
                filas += [(f, EquipoActa.Clase.RETIRADO) for f in retirados]
            if requeridos.is_bound:
                filas += [(f, EquipoActa.Clase.REQUERIDO) for f in requeridos]
            if existentes.is_bound:
                filas += [(f, EquipoActa.Clase.EXISTENTE) for f in existentes]
            cargados_en_sede = 0
            # Solo se enlaza a la hoja de vida un equipo cargado en esta misma sede
            de_la_sede = set(sede.equipos_instalados.values_list("pk", flat=True)) if sede else set()
            for f, clase in filas:
                if not f.has_changed() or not f.cleaned_data.get("equipo"):
                    continue
                e = f.cleaned_data
                instalado = e.get("equipo_instalado") if e.get("equipo_instalado") in de_la_sede else None
                equipo = EquipoActa.objects.create(acta=acta, clase=clase, equipo=e["equipo"], marca=e["marca"],
                                                   equipo_instalado_id=instalado,
                                                   referencia=e.get("referencia") or "", serial=e.get("serial") or "", cantidad=e["cantidad"], observaciones=e["observaciones"],
                                                   propiedad=e.get("propiedad") or "", placa=(e.get("placa") or "").strip().upper(),
                                                   trabajo=e.get("accion") if e.get("accion") in EquipoActa.Trabajo.values else "",
                                                   sistema_equipo=e.get("sistema_equipo") or "", ubicacion=e.get("ubicacion") or "",
                                                   estado_equipo=e.get("estado_equipo") or "")
                for foto in e["fotos"]:
                    FotoEquipo.objects.create(equipo=equipo, archivo=foto, nombre_original=foto.name[:255])
                if clase == EquipoActa.Clase.EXISTENTE and sede:  # lo encontró instalado: queda en los equipos de la sede
                    from . import equipos_existentes
                    cargados_en_sede += equipos_existentes.cargar_en_sede(equipo, sede, request.user, e["fotos"])
                if instalado and clase == EquipoActa.Clase.RETIRADO:  # se desmontó: sale de la sede, queda su hoja de vida
                    from cronograma.models import EquipoInstalado
                    EquipoInstalado.objects.filter(pk=instalado).update(estado=EquipoInstalado.Estado.RETIRADO,
                                                                        actualizado=timezone.now())
            for etapa in EvidenciaActa.Etapa.values:
                for archivo in d.get(f"evidencias_{etapa}") or []:
                    EvidenciaActa.objects.create(acta=acta, etapa=etapa, archivo=archivo, nombre_original=archivo.name[:255],
                                                 subido_por=request.user)
            sobrantes = material_propuesta.guardar(acta, propuesta, request.user)
            inventario.usar_en_acta(acta, usar_activos, usar_insumos, request.user)
            inventario.retirar_en_acta(acta, request.user)
            nombre_tecnico = request.user.get_full_name() or request.user.username
            FirmaActa.objects.create(acta=acta, rol=FirmaActa.Rol.TECNICO, nombre=nombre_tecnico,
                                     cargo=d["cargo_tecnico"], imagen=d["firma_tecnico"])
            if d.get("firma_acompanante"):
                FirmaActa.objects.create(acta=acta, rol=FirmaActa.Rol.ACOMPANANTE, nombre=d["acompanante_nombre"],
                                         cargo=d["acompanante_cargo"], imagen=d["firma_acompanante"])
            if d.get("firma_cliente"):
                FirmaActa.objects.create(acta=acta, rol=FirmaActa.Rol.CLIENTE, nombre=d["recibio"],
                                         cargo=d["cargo_recibio"], imagen=d["firma_cliente"])
            oportunidad = None
            if d.get("oportunidad_servicios") or (d.get("oportunidad_nota") or "").strip():
                oportunidad = OportunidadComercial.objects.create(
                    acta=acta, empresa=empresa, sede=sede, detectada_por=request.user,
                    servicios=d.get("oportunidad_servicios") or [], nota=(d.get("oportunidad_nota") or "").strip(),
                )

            mensaje = (f"Se diligenció el acta de soporte N° {acta.numero} · {acta.actividad} de {acta.get_sistema_display_corto()}"
                       f" · Atención {acta.get_modalidad_display().lower()} · Resultado: {acta.get_resultado_display()}.\n{acta.observaciones}")
            seg = None
            # En un levantamiento comercial «terminar» no es resolver: el ticket vuelve al área comercial
            levantamiento = ticket is not None and _es_levantamiento(ticket)
            if ticket is None:
                pass  # trabajo no programado: el acta queda en el historial de la sede, sin ticket
            elif d.get("marcar_resuelto") and not levantamiento and ticket.estado != E.VISITA_EJECUTADA:
                # Solucionado: el cliente confirma (o se cierra solo). Si no, queda pendiente de nueva visita.
                nuevo = E.VISITA_EJECUTADA if acta.resultado == ActaSoporte.Resultado.SOLUCIONADO else E.PENDIENTE_VISITA
                if etapas.lleva_informe(ticket) and acta.resultado != ActaSoporte.Resultado.PARCIAL:
                    nuevo = E.INFORME  # toma de requerimientos o diagnóstico: falta el informe técnico
                seg = ticket.cambiar_estado(nuevo, request.user, mensaje)
            else:
                seg = Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.COMENTARIO,
                                                 mensaje=mensaje)
                ticket.save(update_fields=["actualizado"])
        if envio_campo:
            transaction.on_commit(lambda: notificaciones.actualizacion_para_cliente(ticket, seg), robust=True)
            transaction.on_commit(lambda: notificaciones.acta_registrada(acta), robust=True)
            if oportunidad:
                transaction.on_commit(lambda: notificaciones.oportunidad_detectada(oportunidad), robust=True)
            return JsonResponse({"numero": acta.numero, "url": acta.get_absolute_url()})
        notificaciones.actualizacion_para_cliente(ticket, seg)
        notificaciones.acta_registrada(acta)
        if oportunidad:
            notificaciones.oportunidad_detectada(oportunidad)
        messages.success(request, f"Acta de soporte N° {acta.numero} registrada."
                         + (f" Se descontaron del inventario {len(usar_activos)} activo(s) y {len(usar_insumos)} insumo(s)."
                            if usar_activos or usar_insumos else "")
                         + (" Gracias por reportar la oportunidad comercial." if oportunidad else "")
                         + (f" Bodega ya sabe que sobraron {len(sobrantes)} ítem(s) de la propuesta para recibírselos." if sobrantes else "")
                         + (f" Se cargaron {cargados_en_sede} equipo(s) encontrados en la sede a su hoja de vida." if cargados_en_sede else ""),
                         extra_tags="acta-guardada")  # borra el borrador del dispositivo (borrador_acta.js)
        if levantamiento:
            # El acta es la constancia de la visita; lo que cotiza comercial es el informe del requerimiento
            messages.info(request, "Ahora diligencie el informe del requerimiento para enviarlo al área Administrativa.")
            return redirect(reverse("ticket_detalle", args=[ticket.radicado]) + "#informe-requerimiento")
        return redirect(acta)

    if envio_campo:
        # Con el nombre del campo, para que el técnico sepa en la app qué le falta
        errores = [f"{form.fields[campo].label}: {texto}" if campo in form.fields else texto
                   for campo, textos in form.errors.items() for texto in textos] + material_errores
        for grupo in (equipos, utilizados, retirados, requeridos, existentes):
            if grupo.is_bound:
                errores.extend(str(error) for error in grupo.non_form_errors())
                errores.extend(texto for fila in grupo.errors for textos in fila.values() for texto in textos)
        return JsonResponse({"error": " ".join(errores)}, status=422)

    # Las tres listas del acta van plegadas; se abre sola la que ya tiene algo (o un error) para no esconderlo
    def _abierta(fs, extra=False):
        return extra or (fs.is_bound and (fs.has_changed() or fs.total_error_count() > 0))

    equipos.abierto = _abierta(equipos)
    utilizados.abierto = _abierta(utilizados, bool(elegidos) or bool(usados) or bool(material_errores) or bool(propuesta))
    requeridos.abierto = _abierta(requeridos)
    existentes.abierto = _abierta(existentes)
    equipos.boton, utilizados.boton = "Agregar equipo intervenido", "Agregar material o equipo que no está en el inventario"
    requeridos.boton = "Agregar material o equipo requerido"
    existentes.boton = "Agregar equipo encontrado en la sede"
    grupos_equipos = [
        ("intervenido", equipos, "Equipos intervenidos", "bi-wrench-adjustable",
         "Los equipos que revisó, reparó, configuró o retiró. Ej.: cámara IP bala, DVR, panel de alarma. Si lo desmontó, "
         "en «¿Qué se hizo?» elija <b>Se retiró</b> e indique de quién es."),
        ("utilizado", utilizados, "Materiales y equipos utilizados", "bi-box-seam",
         "Lo que usó para que el servicio quedara corregido o funcionando. Ej.: router Ruijie, conectores, cable, fuente."),
        ("requerido", requeridos, "Materiales y equipos requeridos", "bi-cart-plus",
         "Lo que hace falta para solucionar y no se tenía en la visita. Ej.: fuente de 12 V, disco duro de 2 TB. "
         "Pasa sola a la tabla de «equipos y materiales requeridos» del informe."),
        ("existente", existentes, "Equipos que ya estaban instalados", "bi-hdd-stack",
         "Todo lo que encontró instalado en la sede y no aparece en «Equipos cargados en la sede»: cámaras, grabadores, "
         "paneles, lectoras, switches, UPS… Queda en la hoja de vida de la sede para que el próximo técnico sepa qué hay. "
         "Si son varios iguales en el mismo lugar, una fila con la cantidad (ej.: 4 cámaras domo en el parqueadero)."
         + (" <b>Esta acta no tiene sede: los equipos quedan solo en el acta.</b>" if not sede else "")),
    ]
    from . import historial_cliente

    actas_previas = actas_visibles(request.user).filter(empresa=empresa, fecha__lte=timezone.now())
    if sede:
        actas_previas = actas_previas.filter(sede=sede)
    elif ticket:
        actas_previas = actas_previas.filter(ticket=ticket)
    else:
        actas_previas = actas_previas.none()
    equipos_sede, sistema_plan = _equipos_de_la_sede(sede, ticket, actas_previas=actas_previas)
    return render(request, "tickets/acta_form.html", {
        "equipos_sede": equipos_sede, "sistema_plan": sistema_plan,
        "ticket": ticket, "empresa": empresa, "sede": sede, "grupos_equipos": grupos_equipos,
        "version_visita": _version_visita(ticket) if ticket else "",
        "identificador_envio": uuid4() if ticket else "",
        "form": form, "equipos": equipos, "utilizados": utilizados, "retirados": retirados, "requeridos": requeridos,
        "existentes": existentes,
        "mat_activos": mat_activos,
        "mat_insumos": [(i, c, usados.get(i.pk, "")) for i, c in mat_insumos],
        "elegidos": {int(pk) for pk in elegidos if str(pk).isdigit()}, "material_errores": material_errores,
        "propuesta_material": propuesta,
        "historial": historial_cliente.resumen(empresa, sede, excluir_ticket=ticket, actas_previas=actas_previas),
    })


def _equipos_de_la_sede(sede, ticket=None, *, actas_previas):
    """Los equipos cargados en la sede (en servicio) para traerlos a «Equipos intervenidos» del acta, y el sistema del
    plan si el ticket es de un mantenimiento programado (esos vienen marcados)."""
    if not sede:
        return [], ""
    from cronograma.models import EjecucionMantenimiento, EquipoInstalado
    from django.db.models import Prefetch

    historial_equipo = (EquipoActa.objects.filter(acta__in=actas_previas)
                        .select_related("acta").order_by("-acta__fecha", "-pk")[:3])
    equipos = list(sede.equipos_instalados.exclude(estado=EquipoInstalado.Estado.RETIRADO)
                   .prefetch_related(Prefetch("registros_acta", queryset=historial_equipo, to_attr="visitas_previas"))
                   .order_by("sistema", "ubicacion", "tipo"))
    sistema = ""
    if ticket is not None:
        sistema = (EjecucionMantenimiento.objects.filter(ticket=ticket).values_list("plan__sistema", flat=True).first()
                   or "")
    return equipos, sistema


@login_required
def archivo_acta(request, tipo, pk):
    """Fotos, firmas y PDF original de las actas: nunca públicos, se valida el acceso al acta."""
    if tipo == "original":
        acta = get_object_or_404(actas_visibles(request.user), pk=pk)
        if not acta.pdf_original:
            raise Http404
        try:
            return FileResponse(acta.pdf_original.open("rb"), as_attachment=False, content_type="application/pdf",
                                filename=f"Acta_{acta.numero}.pdf")
        except FileNotFoundError:
            raise Http404("El archivo ya no está disponible.")
    from .models import DatoReservado

    modelo = {"foto": FotoEquipo, "firma": FirmaActa, "evidencia": EvidenciaActa, "reservado": DatoReservado}.get(tipo)
    if modelo is None:
        raise Http404
    if tipo == "reservado" and not getattr(request.user, "es_personal", False):
        raise Http404  # credenciales e IP: solo personal de JANOTEC
    objeto = get_object_or_404(modelo, pk=pk)
    acta = objeto.equipo.acta if tipo == "foto" else objeto.acta
    get_object_or_404(actas_visibles(request.user), pk=acta.pk)
    campo = objeto.imagen if tipo == "firma" else objeto.archivo
    try:
        return FileResponse(campo.open("rb"), as_attachment=False)
    except FileNotFoundError:
        raise Http404("El archivo ya no está disponible.")


# ============================================================================
# Oportunidades comerciales detectadas en campo (solo área administrativa)
# ============================================================================
@login_required
@comercial_o_supervisor
def oportunidades(request):
    """Oportunidades comerciales detectadas en campo, filtradas por estado y servicio."""
    qs = OportunidadComercial.objects.select_related("empresa", "sede", "detectada_por", "acta", "acta__ticket")
    estado = request.GET.get("estado", "abiertas")
    if estado == "abiertas":
        qs = qs.exclude(estado__in=[OportunidadComercial.Estado.GANADA, OportunidadComercial.Estado.DESCARTADA])
    elif estado in OportunidadComercial.Estado.values:
        qs = qs.filter(estado=estado)
    servicio = request.GET.get("servicio", "")
    if servicio in dict(OportunidadComercial.SERVICIOS):
        # Filtro en Python: los servicios se guardan como lista JSON
        qs = [o for o in qs if servicio in o.servicios]
    conteo = dict(OportunidadComercial.objects.values_list("estado").annotate(n=Count("id")))
    pagina = Paginator(qs, 20).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "tickets/oportunidades.html", {
        "pagina": pagina, "estado": estado, "servicio": servicio, "conteo": conteo, "params": params.urlencode(),
        "estados": OportunidadComercial.Estado.choices, "servicios": OportunidadComercial.SERVICIOS,
    })


@login_required
@comercial_o_supervisor
@require_POST
def oportunidad_actualizar(request, pk):
    """Cambia el estado de una oportunidad y agrega una nota fechada a su seguimiento.
    Solo se vuelve a páginas de la propia plataforma.
    """
    o = get_object_or_404(OportunidadComercial, pk=pk)
    nuevo = request.POST.get("estado")
    nota = request.POST.get("nota", "").strip()
    if nuevo in OportunidadComercial.Estado.values:
        o.estado = nuevo
    if nota:
        fecha = timezone.localtime().strftime("%d/%m/%Y %H:%M")
        quien = request.user.get_full_name() or request.user.username
        o.seguimiento = (o.seguimiento + "\n" if o.seguimiento else "") + f"[{fecha} · {quien}] {nota}"
    o.save()
    messages.success(request, f"Oportunidad de {o.empresa} actualizada: {o.get_estado_display()}.")
    volver = request.POST.get("volver", "")
    if not url_has_allowed_host_and_scheme(volver, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        volver = "oportunidades"  # solo se vuelve a páginas de la propia plataforma
    return redirect(volver or "oportunidades")


# ============================================================================
# Paso 2: recepción y verificación (área técnica)
# ============================================================================
def _recepcionar(ticket, usuario):
    """Pasa el ticket a recepcionado y le avisa al cliente que se está validando su solicitud."""
    seg = ticket.cambiar_estado(
        E.RECEPCIONADO, usuario,
        "Recibimos su solicitud: estamos validando el requerimiento y pronto la asignaremos al cronograma de visitas.",
    )
    notificaciones.actualizacion_para_cliente(ticket, seg)


@login_required
@require_POST
def inventario_listo(request, radicado):
    """Coordinación vio el avance del alistamiento y decide: el ticket pasa de «En inventario» a «Recepcionado»."""
    from django.core.exceptions import PermissionDenied

    from inventario import solicitudes as sol

    if not request.user.es_coordinador:
        raise PermissionDenied
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado != E.EN_INVENTARIO:
        messages.info(request, f"{ticket.radicado} ya no está «En inventario».")
        return redirect(ticket)
    listas = [sol.lista_alistamiento(s) for s in ticket.solicitudes_material.exclude(estado="cancelada")]
    avance = "; ".join(f"{l['solicitud'].numero}: {l['listos']} de {l['total']} listos ({l['solicitud'].get_estado_display().lower()})"
                       for l in listas) or "sin lista de material"
    nota = request.POST.get("nota", "").strip()
    ticket.reingresar(request.user, f"Coordinación revisó el alistamiento en inventario ({avance}) y pasa la instalación "
                                    "a «Recepcionado» para programarla." + (f"\n{nota}" if nota else ""))
    messages.success(request, f"{ticket.radicado} pasó a «Recepcionado»: ya puede programar la instalación en el cronograma.")
    return redirect(ticket)


@login_required
@supervisor_requerido
@require_POST
def recepcionar(request, radicado):
    """El ticket queda en validación del requerimiento, listo para pasar al cronograma."""
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado == E.GENERADO and not ticket.impacto:
        messages.warning(request, f"Antes de recepcionar {ticket.radicado}, defina el nivel de urgencia (baja, media o alta).")
        return redirect(reverse("editar_ticket", args=[ticket.radicado]) + "?recepcionar=1")
    if ticket.estado == E.GENERADO and ticket.por_confirmar:
        messages.warning(request, f"Antes de recepcionar {ticket.radicado}, confirme lo que el cliente no supo: "
                                  + ", ".join(ticket.por_confirmar_display).lower() + ".")
        return redirect(reverse("editar_ticket", args=[ticket.radicado]) + "?recepcionar=1")
    if ticket.estado != E.GENERADO:
        messages.info(request, f"{ticket.radicado} ya estaba {ticket.get_estado_display().lower()}.")
    else:
        _recepcionar(ticket, request.user)
        messages.success(request, f"{ticket.radicado} recepcionado: ya puede arrastrarlo al cronograma.")
    volver = request.POST.get("volver", "")
    if url_has_allowed_host_and_scheme(volver, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(volver)
    return redirect(ticket)


def _valor_mostrable(ticket, campo):
    """Cómo se lee un dato del ticket en el historial («Alta», «Sí», el nombre de la sede…)."""
    campo = {"empresa_nombre": "empresa", "sede_nombre": "sede", "sistema": "sistema_display",
             "falla_nombre": "falla_display", "alturas": "trabajo_alturas", "sst": "acompanamiento_sst"}.get(campo, campo)
    if campo == "disponibilidad":
        return " · ".join(x for x in (ticket.resumen_no_disponible, ticket.restricciones) if x) or "Puede atender siempre"
    valor = getattr(ticket, campo)
    if hasattr(ticket, f"get_{campo}_display"):
        return getattr(ticket, f"get_{campo}_display")() or "—"
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    return str(valor) if valor not in (None, "") else "—"


def _sincronizar_cronograma(ticket, antes):
    """Lleva la corrección a las actividades del cronograma que aún no tienen la autorización enviada."""
    from cronograma.models import Actividad

    avisar = []
    for a in ticket.actividades.all():
        if a.autorizacion == Actividad.Autorizacion.SIN_ENVIAR:
            a.cliente = ticket.empresa.razon_social
            a.sede = ticket.sede.nombre if ticket.sede else ""
            if a.actividad.strip() == antes["descripcion_texto"].strip():
                a.actividad = ticket.descripcion
            if a.notificar_a.replace(" ", "") == antes["correos_texto"].replace(" ", ""):
                a.notificar_a = " ; ".join(ticket.correos_respuesta)
            a.trabajo_alturas, a.sst = ticket.trabajo_alturas, ticket.acompanamiento_sst or a.sst
        else:
            avisar.append(a)
        a.calcular_choque()
        a.save()
    return avisar


@login_required
@supervisor_requerido
def editar_ticket(request, radicado):
    """El área técnica (casi siempre Guana, tras hablar con el cliente) corrige lo que el cliente puso por error.

    Queda en el historial qué decía antes y qué dice ahora, con el motivo; si se marca, el cliente
    recibe el resumen del ajuste. Las actividades del cronograma sin autorización enviada se actualizan.
    """
    ticket = obtener_ticket(request.user, radicado)
    original = Ticket.objects.get(pk=ticket.pk)  # el form modifica `ticket` al validar
    form = RadicacionForm(request.POST or None, request.FILES or None, instance=ticket, usuario=request.user)
    if request.method == "POST" and form.is_valid():
        motivo = request.POST.get("motivo_ajuste", "").strip()[:500]
        informar = request.POST.get("informar_cliente") == "on"
        campos = [c for c in form.changed_data if c in form.fields and c not in ("archivos", "latitud", "longitud")
                  and not c.startswith("nd_") and c != "contacto_copias"]
        if "contacto_copias" in form.changed_data and "contacto_email" not in campos:
            campos.append("contacto_email")  # las copias se guardan junto al correo principal
        cambio_disponibilidad = any(c.startswith("nd_") for c in form.changed_data)
        antes = {c: _valor_mostrable(original, c) for c in campos}
        antes["disponibilidad"] = _valor_mostrable(original, "disponibilidad")
        antes["descripcion_texto"], antes["correos_texto"] = original.descripcion, " ; ".join(original.correos_respuesta)
        with transaction.atomic():
            form.save()
            ticket.refresh_from_db()
            lineas = [f"• {form.fields[c].label}: {antes[c]} → {_valor_mostrable(ticket, c)}" for c in campos
                      if antes[c] != _valor_mostrable(ticket, c)]
            if cambio_disponibilidad:
                lineas.append(f"• Cuándo no puede atender: {antes['disponibilidad']} → {_valor_mostrable(ticket, 'disponibilidad')}")
            seg = None
            if lineas or form.cleaned_data["archivos"]:
                detalle = "\n".join(lineas) or "• Se agregaron adjuntos."
                seg = Seguimiento.objects.create(
                    ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                    mensaje="Datos de la solicitud corregidos:\n" + detalle + (f"\nMotivo: {motivo}" if motivo else ""),
                )
            _guardar_adjuntos(ticket, form.cleaned_data["archivos"], request.user, seg)
            visible = None
            if informar and lineas:
                visible = Seguimiento.objects.create(
                    ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.COMENTARIO,
                    mensaje="Ajustamos su solicitud según lo conversado con usted:\n" + "\n".join(lineas)
                            + (f"\n{motivo}" if motivo else ""),
                )
            con_autorizacion = _sincronizar_cronograma(ticket, antes) if lineas else []
            confirmados = original.por_confirmar_display
            ticket.por_confirmar, ticket.confirmado_por, ticket.confirmado_en = [], request.user, timezone.now()
            ticket.save(update_fields=["por_confirmar", "confirmado_por", "confirmado_en", "actualizado"])
            if confirmados:
                Seguimiento.objects.create(
                    ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                    mensaje="Confirmó lo que el cliente no supo al radicar: " + ", ".join(confirmados).lower() + ".")
            recepcionado = request.POST.get("recepcionar") == "1" and ticket.estado == E.GENERADO
            if recepcionado:
                _recepcionar(ticket, request.user)
        if visible:
            notificaciones.actualizacion_para_cliente(ticket, visible)
        if recepcionado:
            messages.success(request, f"{ticket.radicado} confirmado y recepcionado: ya puede arrastrarlo al cronograma.")
        elif not lineas:
            messages.info(request, "Datos confirmados." if confirmados else "No hubo cambios en los datos.")
        else:
            messages.success(request, f"Solicitud corregida ({len(lineas)} cambio{'s' if len(lineas) != 1 else ''})."
                             + (" Se le informó al cliente." if visible else ""))
        rojas = [a for a in ticket.actividades.all() if a.choque]
        if rojas:
            messages.error(request, f"¡Atención! Con la nueva disponibilidad, la visita programada cruza: {rojas[0].choque}")
        if con_autorizacion:
            messages.warning(request, "Esta solicitud ya tiene la autorización de ingreso enviada al cliente: si el cambio "
                                      "afecta la visita, edítela en el cronograma y reenvíe la autorización.")
        return redirect(ticket)
    return render(request, "tickets/editar_ticket.html", {"form": form, "ticket": ticket,
                                                          "recepcionar": request.GET.get("recepcionar") == "1",
                                                          "motivo": request.POST.get("motivo_ajuste", ""),
                                                          "informar": request.POST.get("informar_cliente") == "on"})


# ============================================================================
# Etapas del servicio e informe técnico
# ============================================================================
@login_required
@supervisor_requerido
@require_POST
def guardar_etapas(request, radicado):
    """Fecha estimada y nota visible al cliente de cada etapa."""
    from . import etapas

    ticket = obtener_ticket(request.user, radicado)
    n = etapas.guardar_etapas(ticket, request.POST)
    if n:
        Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                                   mensaje=f"Actualizó las fechas estimadas y notas de {n} etapa(s) para el cliente.")
        ticket.save(update_fields=["actualizado"])
    messages.success(request, "Etapas actualizadas: el cliente ya las ve." if n else "No hubo cambios en las etapas.")
    return redirect(ticket)


def _puede_entregar_informe(usuario, ticket):
    """Coordinación, o quien puede diligenciar el acta del ticket, entrega el informe técnico."""
    return usuario.es_supervisor or _puede_diligenciar_acta(usuario, ticket)


def _adjuntar_informe_aprobado(ticket, seguimiento, aprobado, usuario):
    with aprobado.archivo.open("rb") as archivo:
        return Adjunto.objects.create(
            ticket=ticket, seguimiento=seguimiento,
            archivo=ContentFile(archivo.read(), name=os.path.basename(aprobado.archivo.name)),
            nombre_original=f"{'Informe_de_entrega' if aprobado.es_entrega else 'Informe_tecnico'}_{ticket.radicado}.pdf",
            tamano=aprobado.archivo.size, subido_por=usuario, es_informe=True,
        )


def _confirmar_entrega_informe_cliente(ticket, usuario):
    return ticket.cambiar_estado(
        E.VISITA_EJECUTADA, usuario,
        "Le entregamos el informe técnico. Por favor confírmenos si quedó conforme o si necesita algo más.")


@login_required
@personal_requerido
@require_POST
def entregar_informe(request, radicado):
    """Informe en elaboración → al cliente (confirma o se cierra solo) o a comercial para la propuesta."""
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado != E.INFORME or not _puede_entregar_informe(request.user, ticket):
        messages.error(request, "El informe se entrega cuando el ticket está «Informe en elaboración».")
        return redirect(ticket)
    nota = request.POST.get("nota", "").strip()
    destino = request.POST.get("destino")
    archivos = request.FILES.getlist("informe")
    from . import informe as inf

    borrador = inf.vigente(ticket)
    # Ningún informe sale sin la aprobación de dirección. La excepción es la entrega urgente: coordinación la hace
    # con un motivo, queda en el historial y dirección recibe el aviso para revisarla después.
    urgente = request.POST.get("urgente") == "1"
    motivo_urgencia = " ".join(request.POST.get("motivo_urgencia", "").split())[:500]
    if not (borrador and borrador.aprobado) and not request.user.es_direccion:
        if not (urgente and request.user.revisa_informes):
            messages.error(request, "El informe debe estar aprobado por dirección antes de entregarlo. Si es urgente, "
                                    "coordinación puede entregarlo marcando «Entrega urgente» con el motivo.")
            return redirect(ticket)
        if len(motivo_urgencia) < 10:
            messages.error(request, "Escriba el motivo de la entrega urgente (mínimo 10 caracteres).")
            return redirect(ticket)
    else:
        urgente = False
    aprobado = borrador if borrador and borrador.aprobado and borrador.archivo and not archivos else None
    if not archivos and not nota and not aprobado:
        messages.error(request, "Adjunte el informe (PDF) o escriba sus conclusiones.")
        return redirect(ticket)
    if any(os.path.splitext(a.name)[1].lower() not in (".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png") or
           a.size > settings.ADJUNTO_MAX_MB * 1024 * 1024 for a in archivos):
        messages.error(request, f"El informe debe ser PDF, Word o imagen de máximo {settings.ADJUNTO_MAX_MB} MB.")
        return redirect(ticket)
    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
        if ticket.estado != E.INFORME or not _puede_entregar_informe(request.user, ticket):
            messages.error(request, "El estado o la asignación del ticket cambió antes de entregar el informe.")
            return redirect(ticket)
        seg = Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.COMENTARIO,
                                         mensaje="Informe técnico" + (f": {nota}" if nota else " entregado."))
        if urgente:
            Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                                       mensaje=f"Entrega urgente sin aprobación de dirección. Motivo: {motivo_urgencia}")
            transaction.on_commit(lambda: notificaciones.informe_urgente(ticket, request.user, motivo_urgencia, destino))
        aprendido = ""
        for a in archivos:
            Adjunto.objects.create(ticket=ticket, seguimiento=seg, archivo=a, nombre_original=a.name[:255], tamano=a.size,
                                   subido_por=request.user, es_informe=True)
            if not aprendido and request.user.es_supervisor:
                # Un informe hecho por fuera: se compara con el de la plataforma para que ella aprenda (nunca frena la entrega)
                from .aprender_informe import aprender
                try:
                    with transaction.atomic():
                        aprendido = aprender(ticket, borrador, a, a.name, request.user)
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception("No se pudo comparar el informe subido de %s", ticket.radicado)
        if aprendido:
            messages.info(request, f"La plataforma comparó su informe con el que ella redactó: el suyo trae {aprendido}. "
                                   "Quedó en Gestión → Ejemplos de redacción para que lo apruebe y aprenda de él.")
        if aprobado:  # el informe que coordinación pasó a limpio
            _adjuntar_informe_aprobado(ticket, seg, aprobado, request.user)
        if destino == "comercial":
            from comercial import servicios as com
            if borrador and borrador.filas_requeridas():
                # Lo que se cotiza ya está en la tabla del informe: pasa tal cual, sin escribirlo otra vez
                servicios_txt, materiales_txt = borrador.servicios.strip(), borrador.materiales_para_comercial()
            else:
                # Sin tabla en el informe: la de «Si pasa a Administrativo» (escrita o leída del archivo subido)
                suministros, servicios_txt, imagenes = _tabla_requeridos(request)
                servicios_txt = servicios_txt or request.POST.get("servicios", "").strip()
                materiales_txt = (InformeBorrador(suministros=suministros).materiales_para_comercial()
                                  or request.POST.get("materiales", "").strip())
                if borrador:
                    _guardar_tabla_en_informe(borrador, suministros, servicios_txt, imagenes)
            if not servicios_txt and not materiales_txt:
                transaction.set_rollback(True)
                messages.error(request, "Para pasar a Administrativo escriba los servicios a cotizar, los materiales y equipos a "
                                        "suministrar, o ambos (con ellos se arma la propuesta y bodega alista lo aprobado).")
                return redirect(ticket)
            com.pasar_a_propuesta(ticket, request.user, nota or "Ver el informe técnico adjunto.",
                                  servicios=servicios_txt, materiales=materiales_txt)
            messages.success(request, f"Informe entregado: {ticket.radicado} pasó al área Administrativa para la propuesta.")
        else:
            seg_estado = _confirmar_entrega_informe_cliente(ticket, request.user)
            notificaciones.actualizacion_para_cliente(ticket, seg_estado)
            messages.success(request, "Informe entregado: el cliente lo ve al consultar su solicitud.")
    return redirect(ticket)


@login_required
@personal_requerido
@require_POST
def leer_materiales_informe(request, radicado):
    """Lee la tabla de equipos y materiales del informe subido (Word o PDF) para llenar «Si pasa a Administrativo».

    Responde JSON {filas, mensaje}; no guarda nada: la persona revisa la tabla antes de pasarla a comercial."""
    from django.http import JsonResponse

    from . import lectura_informe

    ticket = obtener_ticket(request.user, radicado)
    if not _puede_entregar_informe(request.user, ticket):
        raise PermissionDenied
    for archivo in request.FILES.getlist("informe"):
        if archivo.size > settings.ADJUNTO_MAX_MB * 1024 * 1024:
            continue
        try:
            filas = lectura_informe.leer(archivo, archivo.name)
        except lectura_informe.LecturaNoDisponible as e:
            return JsonResponse({"filas": [], "mensaje": str(e)})
        if filas:
            return JsonResponse({"filas": filas, "mensaje": f"Se trajeron {len(filas)} fila(s) de «{archivo.name}». "
                                                            "Revíselas antes de pasar a Administrativo."})
    return JsonResponse({"filas": [], "mensaje": "No se encontró la tabla de equipos y materiales en el archivo: "
                                                 "escríbala en la tabla."})


def _guardar_tabla_en_informe(borrador, suministros, servicios, imagenes):
    """Lo ajustado en «Si pasa a Administrativo» queda también en la tabla del informe, para que ambos digan lo mismo.

    Solo si el informe aún no está aprobado (el aprobado ya es un documento oficial y no se toca)."""
    from .models import ImagenEquipoInforme

    if borrador.aprobado:
        return
    borrador.suministros, borrador.servicios = suministros, servicios
    borrador.save(update_fields=["suministros", "servicios", "actualizado"])
    for descripcion, archivo in imagenes.items():
        if os.path.splitext(archivo.name)[1].lower() in (".jpg", ".jpeg", ".png", ".webp"):
            borrador.imagenes_equipos.filter(descripcion=descripcion).delete()
            ImagenEquipoInforme.objects.create(borrador=borrador, descripcion=descripcion[:300], archivo=archivo)


def _borrador_o_404(ticket):
    """El borrador vigente del informe del ticket; si no tiene, la página no existe."""
    from . import informe as inf

    borrador = inf.vigente(ticket)
    if borrador is None:
        raise Http404("Este ticket no tiene borrador de informe.")
    return borrador


def _informe_abierto(ticket):
    """El borrador se trabaja con el ticket en «Informe en elaboración» o en el levantamiento pedido por comercial."""
    return ticket.estado == E.INFORME or _es_levantamiento(ticket)


def _puede_reabrir_informe(usuario, borrador):
    return bool(borrador and borrador.aprobado and (
        usuario.es_direccion or (usuario.es_coordinador and
                                 usuario.pk in (borrador.creado_por_id, borrador.aprobado_por_id))
    ))


def _puede_corregir_informe_entregado(usuario, ticket, borrador):
    if not borrador or _informe_abierto(ticket):
        return False
    urgentes = ticket.seguimientos.filter(interno=True, mensaje__startswith="Entrega urgente sin aprobación de dirección.")
    responsable = usuario.es_direccion or (usuario.es_coordinador and (
        usuario.pk in (borrador.creado_por_id, borrador.aprobado_por_id) or urgentes.filter(autor=usuario).exists()
    ))
    return responsable and (urgentes.exists() or ticket.adjuntos.filter(es_informe=True).exists())


def _ticket_para_informe(usuario, radicado):
    try:
        return obtener_ticket(usuario, radicado)
    except Http404:
        if usuario.es_coordinador:
            from . import informe as inf

            ticket = Ticket.objects.filter(radicado=radicado).first()
            if ticket and _puede_corregir_informe_entregado(usuario, ticket, inf.vigente(ticket)):
                return ticket
        raise


def _guardar_zonas(request, borrador):
    """Zonas del estudio: nombre, qué se hará y fotos de la visual. Devuelve los errores (fotos que no son imagen)."""
    from .models import FotoZona, ZonaInforme

    errores = []

    def fotos(campo, zona):
        """Guarda las fotos de una zona del informe; las que no son imagen se reportan como error."""
        for f in request.FILES.getlist(campo):
            if os.path.splitext(f.name)[1].lower() not in (".jpg", ".jpeg", ".png", ".webp"):
                errores.append(f"«{f.name}» no es una foto (jpg, png, webp).")
                continue
            FotoZona.objects.create(zona=zona, archivo=f, nombre_original=f.name[:255])

    FotoZona.objects.filter(zona__borrador=borrador, pk__in=[
        int(k.split("-")[1]) for k in request.POST if re.fullmatch(r"foto-\d+-borrar", k)]).delete()
    for zona in borrador.zonas.all():
        p = f"zona-{zona.pk}-"
        if request.POST.get(p + "borrar"):
            zona.delete()
            continue
        nombre = request.POST.get(p + "nombre", "").strip()[:150]
        if nombre:
            zona.nombre, zona.descripcion = nombre, request.POST.get(p + "descripcion", "").strip()
            if (request.POST.get(p + "orden") or "").isdigit():
                zona.orden = int(request.POST[p + "orden"])
            zona.save()
        fotos(p + "fotos", zona)
    nombre = request.POST.get("zona-nueva-nombre", "").strip()[:150]
    if nombre:
        ultima = borrador.zonas.order_by("-orden").first()
        zona = ZonaInforme.objects.create(borrador=borrador, nombre=nombre, orden=(ultima.orden + 1 if ultima else 1),
                                          descripcion=request.POST.get("zona-nueva-descripcion", "").strip())
        fotos("zona-nueva-fotos", zona)
    elif request.FILES.getlist("zona-nueva-fotos"):
        errores.append("Escriba el nombre de la zona nueva para guardar sus fotos.")
    return errores


def _tabla_requeridos(request):
    """Lee la tabla de equipos y materiales requeridos del formulario (fila-N-campo).

    Devuelve (suministros, servicios, {descripción: imagen subida}) con las líneas en el formato que guarda el informe:
    «cantidad descripción | referencia | marca» para los equipos y «1 descripción» para la mano de obra.
    """
    total = request.POST.get("filas-total", "")
    suministros, servicios, imagenes = [], [], {}
    for i in range(min(int(total) if total.isdigit() else 0, 300)):
        p = f"fila-{i}-"

        def campo(nombre):
            """El texto de la celda en una sola línea y sin «|», que separa las columnas al guardar."""
            return " ".join(request.POST.get(p + nombre, "").replace("|", "/").split())

        descripcion = campo("descripcion")
        if not descripcion:
            continue
        if request.POST.get(p + "tipo") == "servicio":
            servicios.append(f"1 {descripcion}")
            continue
        suministros.append(f"{campo('cantidad') or '1'} {descripcion} | {campo('referencia')} | {campo('marca')}")
        if request.FILES.get(p + "imagen"):
            imagenes[descripcion] = request.FILES[p + "imagen"]
    return "\n".join(suministros), "\n".join(servicios), imagenes


@login_required
@personal_requerido
def informe_borrador(request, radicado):
    """Borrador del informe armado desde el acta: se corrige aquí, coordinación lo envía a dirección y dirección
    lo aprueba (pasa a limpio) o lo devuelve con observaciones. Aprobado, se entrega o pasa a comercial."""
    from . import informe as inf

    ticket = _ticket_para_informe(request.user, radicado)
    if not _puede_entregar_informe(request.user, ticket):
        raise PermissionDenied
    borrador = inf.vigente(ticket)
    puede_corregir_entregado = _puede_corregir_informe_entregado(request.user, ticket, borrador)
    es_correccion = bool(borrador and borrador.correccion_de_id)
    en_informe = _informe_abierto(ticket) or (es_correccion and puede_corregir_entregado)
    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion == "corregir_entregado":
            with transaction.atomic():
                actual_ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
                actual = inf.vigente(actual_ticket)
                if not _puede_corregir_informe_entregado(request.user, actual_ticket, actual):
                    raise PermissionDenied
                if actual.aprobado or not actual.correccion_de_id:
                    inf.copiar_para_corregir(actual, request.user)
                    messages.success(request, "Versión de corrección creada. El informe entregado se conserva.")
            return redirect("informe_borrador", radicado)
        if not en_informe:
            messages.error(request, "El borrador se trabaja mientras el ticket está «Informe en elaboración» o en el levantamiento.")
            return redirect(ticket)
        tipo = request.POST.get("tipo") if request.POST.get("tipo") in InformeBorrador.Tipo.values else None
        tipo_final = tipo or (borrador.tipo if borrador else inf.tipo_sugerido(ticket))
        if accion in ("generar", "redactar") and tipo_final != InformeBorrador.Tipo.ESTUDIO and not ticket.actas.exists():
            messages.error(request, "Primero diligencie el acta de la visita: de ella sale el borrador del informe.")
            return redirect(ticket)
        if accion in ("generar", "redactar") and tipo == InformeBorrador.Tipo.ENTREGA and not inf.es_instalacion(ticket):
            messages.error(request, "El informe de entrega del proyecto es solo para las instalaciones.")
            return redirect(ticket)
        if accion in ("generar", "redactar"):
            from .revision_acta import pendientes

            por_revisar = [f"N.º {a.numero} ({pendientes(a)})" for a in ticket.actas.all() if pendientes(a)]
            if por_revisar:
                messages.warning(request, "Ojo: hay actas con puntos sin revisar (cantidades o datos que no cuadran): "
                                          + ", ".join(por_revisar) + ". Revíselos en cada acta y vuelva a redactar.")
        if accion == "generar" and borrador is None:
            borrador = inf.generar(ticket, request.user, tipo=tipo)
            Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                                       mensaje=f"Generó el borrador del {borrador.get_tipo_display().split(' (')[0].lower()}.")
            messages.success(request, "Borrador generado. Revíselo y corrija lo que haga falta." + (
                " Agregue las zonas con sus fotos y la tabla de equipos y materiales." if borrador.es_estudio else ""))
            return redirect("informe_borrador", radicado)
        if borrador is None:
            return redirect(ticket)
        if accion == "reabrir":
            if not _informe_abierto(ticket) or not _puede_reabrir_informe(request.user, borrador):
                raise PermissionDenied
            with transaction.atomic():
                borrador.estado = InformeBorrador.Estado.BORRADOR
                borrador.save(update_fields=["estado", "actualizado"])
                Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA,
                                           interno=True, mensaje="Devolvió el informe técnico a borrador para corregirlo.")
            messages.info(request, "El informe volvió a borrador: ya se puede corregir.")
            return redirect("informe_borrador", radicado)
        if borrador.aprobado:
            messages.error(request, "El informe ya está aprobado. Use «Editar informe aprobado» para volver a borrador.")
            return redirect("informe_borrador", radicado)
        if borrador.en_revision and not request.user.es_direccion:
            messages.error(request, "El informe está en revisión de dirección: solo dirección lo corrige, lo aprueba o lo devuelve.")
            return redirect("informe_borrador", radicado)
        if (accion == "aprobar" and not request.user.es_direccion
                or accion == "enviar" and not (request.user.revisa_informes or request.user.es_direccion)
                or accion == "listo" and not (request.user.lleva_cronograma and not request.user.revisa_informes)
                or accion == "devolver_autor" and not (request.user.revisa_informes and borrador.listo_para_revisar)):
            raise PermissionDenied
        if accion == "devolver_autor":
            motivo = request.POST.get("motivo_autor", "").strip()
            if len(motivo) < 5:
                messages.error(request, "Escriba qué hay que corregir para devolver el informe.")
                return redirect("informe_borrador", radicado)
            inf.devolver_al_autor(borrador, request.user, motivo[:1000])
            messages.info(request, "Informe devuelto a quien lo redactó, con sus observaciones.")
            return redirect(ticket)
        if accion == "devolver":
            if not (request.user.es_direccion and borrador.en_revision):
                raise PermissionDenied
            motivo = request.POST.get("motivo", "").strip()
            if len(motivo) < 5:
                messages.error(request, "Escriba qué hay que corregir para devolver el informe.")
                return redirect("informe_borrador", radicado)
            inf.devolver(borrador, request.user, motivo[:1000])
            messages.info(request, "Informe devuelto a coordinación con sus observaciones.")
            return redirect(ticket)
        if accion == "redactar":
            inf.generar(ticket, request.user, borrador, tipo=tipo)
            messages.info(request, "Se volvió a redactar el texto con los datos actuales del acta." + (
                " Las zonas, fotos y equipos que ya había escrito se conservan." if borrador.es_estudio else ""))
            return redirect("informe_borrador", radicado)
        datos, imagenes = request.POST, {}
        if "filas-total" in request.POST:  # la tabla de requeridos llega fila por fila
            datos = request.POST.copy()
            datos["suministros"], datos["servicios"], imagenes = _tabla_requeridos(request)
        form = InformeBorradorForm(datos, instance=borrador)
        if form.is_valid():
            with transaction.atomic():
                borrador = form.save()
                errores = _guardar_zonas(request, borrador) if borrador.es_estudio else []
                from .models import ImagenEquipoInforme
                for descripcion, archivo in imagenes.items():
                    if os.path.splitext(archivo.name)[1].lower() not in (".jpg", ".jpeg", ".png", ".webp"):
                        errores.append(f"«{archivo.name}» no es una imagen (jpg, png, webp).")
                        continue
                    borrador.imagenes_equipos.filter(descripcion=descripcion).delete()
                    ImagenEquipoInforme.objects.create(borrador=borrador, descripcion=descripcion[:300], archivo=archivo)
            for e in errores:
                messages.warning(request, e)
            if accion == "listo" and not errores:
                if borrador.es_estudio and not (borrador.suministros.strip() or borrador.servicios.strip()):
                    messages.error(request, "Antes de pasarlo a revisión escriba los equipos y materiales requeridos, los "
                                            "servicios, o ambos: con ellos administrativa arma la propuesta.")
                    return redirect("informe_borrador", radicado)
                inf.pasar_a_revision(borrador, request.user)
                messages.success(request, "Informe pasado a revisión del Coordinador TIC. Le avisamos por correo.")
                return redirect(ticket)
            if accion in ("enviar", "aprobar") and not errores:
                if borrador.es_estudio and not (borrador.suministros.strip() or borrador.servicios.strip()):
                    messages.error(request, "Antes de enviarlo o aprobarlo escriba los equipos y materiales requeridos, los "
                                            "servicios, o ambos: con ellos administrativa arma la propuesta.")
                    return redirect("informe_borrador", radicado)
                if accion == "enviar":
                    inf.enviar_a_direccion(borrador, request.user)
                    messages.success(request, "Informe enviado a dirección para su revisión y aprobación.")
                    return redirect("informe_borrador", radicado) if es_correccion else redirect(ticket)
                inf.aprobar(borrador, request.user)
                Seguimiento.objects.create(ticket=ticket, autor=request.user, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                                           mensaje=("Aprobó la versión corregida del informe técnico." if es_correccion else
                                                    "Aprobó el informe técnico y lo pasó a limpio: ya se puede entregar."))
                from . import notificaciones as notif
                notif.informe_revisado(borrador, request.user, aprobado=True)
                messages.success(request, "Versión corregida aprobada. Puede descargar el PDF desde el informe."
                                 if es_correccion else "Informe aprobado y pasado a limpio. Ahora elija a quién se entrega."
                                 if not _es_levantamiento(ticket) else
                                 "Informe aprobado y pasado a limpio. Ya puede enviar el levantamiento al área Administrativa.")
                return redirect("informe_borrador", radicado) if es_correccion else redirect(ticket)
            if not errores:
                messages.success(request, "Cambios del borrador guardados.")
            return redirect("informe_borrador", radicado)
    else:
        form = InformeBorradorForm(instance=borrador) if borrador else None
    if borrador is None:
        return redirect(ticket)
    return render(request, "tickets/informe_borrador.html", {
        "ticket": ticket, "borrador": borrador, "form": form, "en_informe": en_informe,
        "zonas": borrador.zonas.prefetch_related("fotos") if borrador.es_estudio else [],
        "filas_requeridas": _filas_para_editar(borrador), "es_instalacion": inf.es_instalacion(ticket),
        "puede_aprobar": request.user.es_direccion,
        "puede_corregir_entregado": puede_corregir_entregado and (not es_correccion or borrador.aprobado),
        "es_correccion": es_correccion,
        "puede_reabrir_informe": _informe_abierto(ticket) and _puede_reabrir_informe(request.user, borrador),
        "puede_enviar": request.user.revisa_informes and not request.user.es_direccion,
        "puede_pasar_revision": request.user.lleva_cronograma and not request.user.revisa_informes,
        "bloqueado": borrador.en_revision and not request.user.es_direccion})


def _filas_para_editar(borrador):
    """Las filas de la tabla de requeridos con el origen de su imagen («propia», «catalogo» o vacío)."""
    from . import informe as inf

    filas = borrador.filas_requeridas()
    imagenes = inf.imagenes_del_catalogo([f["descripcion"] for f in filas if not f["servicio"]])
    propias = {inf._sin_tildes(i.descripcion) for i in borrador.imagenes_equipos.all()}
    for f in filas:
        f["imagen"] = ("propia" if inf._sin_tildes(f["descripcion"]) in propias else
                       "catalogo" if f["descripcion"] in imagenes else "")
    return filas


@login_required
@personal_requerido
def foto_zona(request, pk):
    """Fotos de las zonas del estudio: solo para quien trabaja el informe del ticket."""
    from .models import FotoZona

    foto = get_object_or_404(FotoZona.objects.select_related("zona__borrador__ticket"), pk=pk)
    ticket = _ticket_para_informe(request.user, foto.zona.borrador.ticket.radicado)
    if not _puede_entregar_informe(request.user, ticket):
        raise PermissionDenied
    try:
        return FileResponse(foto.archivo.open("rb"), as_attachment=False)
    except FileNotFoundError:
        raise Http404("La foto ya no está disponible.")


@login_required
@personal_requerido
def informe_borrador_pdf(request, radicado):
    """PDF del informe: con marca de agua mientras es borrador; en limpio desde que coordinación lo envía a dirección
    (dirección revisa el documento como quedaría, y lo corrige o lo aprueba); el archivo definitivo si ya se aprobó."""
    from . import informe as inf

    ticket = _ticket_para_informe(request.user, radicado)
    if not _puede_entregar_informe(request.user, ticket):
        raise PermissionDenied
    borrador = _borrador_o_404(ticket)
    if borrador.aprobado and borrador.archivo:
        try:
            return FileResponse(borrador.archivo.open("rb"), as_attachment=False,
                                filename=f"{'Informe_de_entrega' if borrador.es_entrega else 'Informe_tecnico'}_{ticket.radicado}.pdf",
                                content_type="application/pdf")
        except FileNotFoundError:
            pass
    nombre, contenido = inf.pdf(borrador, definitivo=borrador.en_revision)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = f'inline; filename="{nombre}"'
    return respuesta


def visita_ejecutada(request, radicado):
    """21/12/2026: el acta ya se guardó pero sin «Marcar la visita como ejecutada»: el ticket seguía pidiendo el acta.
    Con la última acta del ticket se avanza igual que al guardarla con la casilla marcada."""
    ticket = obtener_ticket(request.user, radicado)
    if not (request.user.es_supervisor or _puede_diligenciar_acta(request.user, ticket)):
        raise PermissionDenied
    acta = ticket.actas.order_by("-fecha", "-numero").first()
    if acta is None or ticket.estado not in (E.EN_CRONOGRAMA, E.AUTORIZADO, E.RECEPCIONADO, E.PENDIENTE_VISITA):
        messages.error(request, "El ticket no tiene un acta pendiente de marcar como ejecutada.")
        return redirect(ticket)
    if _es_levantamiento(ticket):
        messages.error(request, "Es un levantamiento comercial: después del acta diligencie el informe del requerimiento.")
        return redirect(ticket)
    nuevo = E.VISITA_EJECUTADA if acta.resultado == ActaSoporte.Resultado.SOLUCIONADO else E.PENDIENTE_VISITA
    if etapas.lleva_informe(ticket) and acta.resultado != ActaSoporte.Resultado.PARCIAL:
        nuevo = E.INFORME
    with transaction.atomic():
        seg = ticket.cambiar_estado(nuevo, request.user, f"Visita ejecutada según el acta de soporte N° {acta.numero} · "
                                                         f"Resultado: {acta.get_resultado_display()}.")
    notificaciones.actualizacion_para_cliente(ticket, seg)
    messages.success(request, f"Listo: con el acta N° {acta.numero} el ticket quedó en «{ticket.get_estado_display()}».")
    return redirect(ticket)


@login_required
@require_POST
def omitir_paso(request, radicado):
    """Coordinación omite el paso actual del área técnica (con motivo): se habilita el siguiente."""
    if request.POST.get("accion") == "visita_ejecutada":  # el acta ya está: se marca la visita (sin omitir nada)
        return visita_ejecutada(request, radicado)
    if not request.user.es_supervisor:
        raise PermissionDenied
    ticket = obtener_ticket(request.user, radicado)
    info = pasos.calcular(ticket)
    clave = request.POST.get("paso", "")
    motivo = request.POST.get("motivo", "").strip()
    if not info or not info["paso"] or info["paso"]["clave"] != clave or clave not in pasos.OMITIBLES:
        messages.error(request, "Solo se puede omitir el paso en que va el ticket.")
    elif len(motivo) < 10:
        messages.error(request, "Escriba por qué se omite el paso (mínimo 10 caracteres): queda en el historial.")
    else:
        pasos.omitir(ticket, clave, motivo, request.user)
        messages.success(request, f"Se omitió «{info['paso']['nombre']}». Ya está habilitado el paso siguiente.")
    return redirect(ticket)


# ============================================================================
# Aplazamiento de una visita programada (solo el coordinador del área técnica)
# ============================================================================
@login_required
@require_POST
def aplazar(request, radicado):
    """La visita programada se aplaza: sale del cronograma, vuelve a «Por programar» y queda el motivo resaltado."""
    from django.core.exceptions import PermissionDenied

    from cronograma import servicios as crono

    if not request.user.es_coordinador:
        raise PermissionDenied
    ticket = obtener_ticket(request.user, radicado)
    if ticket.estado not in (E.EN_CRONOGRAMA, E.AUTORIZADO):
        messages.error(request, "Solo se aplaza una visita que está programada en el cronograma.")
        return redirect(ticket)
    form = AplazarForm(request.POST)
    if not form.is_valid():
        errores = [e for lista in form.errors.values() for e in lista]
        messages.error(request, "No se aplazó: " + " ".join(errores))
        return redirect(f"{ticket.get_absolute_url()}#aplazar")
    d = form.cleaned_data
    aplazamiento = crono.aplazar_visita(ticket, request.user, d["motivo"], d["detalle"].strip(), d["informar_cliente"])
    messages.success(request, f"Visita aplazada (aplazamiento n.º {aplazamiento.numero}). El ticket volvió a «Recepcionado»: "
                              "ya puede reprogramarlo en el cronograma; "
                              "se avisó a los técnicos" + (" y al cliente." if d["informar_cliente"] else "."))
    return redirect(ticket)


@login_required
def area(request, clave):
    """Un área del menú lateral (10/12/2026): sus opciones en tarjetas, en el orden del paso a paso y con lo pendiente."""
    from . import menu
    from .context_processors import empresa

    contexto = empresa(request)
    datos = menu.tarjetas_area(contexto["menu"], clave)
    if datos is None:
        raise Http404("Esta área no está en su menú.")
    # Las revisiones automáticas que antes hacía «Mi día» (cierre automático, alertas de inventario y propuestas sin
    # respuesta) corren al abrir cualquier área
    cierre.revisar_si_toca()
    from comercial import sin_respuesta
    from inventario import alertas

    alertas.revisar_si_toca()
    sin_respuesta.revisar_si_toca()
    grupos = agenda.pendientes_del_area(request.user, clave, [a["area"] for a in contexto["menu"]["areas"]])
    # 10/12/2026: los pendientes no van en una lista larga al final: los que no tienen ya su tarjeta (visitas sin
    # acta, autorizaciones del cliente, devueltos…) son una tarjeta más, con su número; al abrirla se ve la lista
    tarjetas = [{"nombre": g["titulo"], "icono": g["icono"], "descripcion": g["ayuda"], "contador": len(g["items"]),
                 "contador_clase": "danger" if g["urgentes"] else "warning", "contador_ayuda": "por atender",
                 "url": reverse("area_pendientes", args=[clave, g["clave"]])}
                for g in grupos if g["items"] and g["clave"] not in PENDIENTES_CON_TARJETA]
    if tarjetas:
        datos["secciones"].insert(1 if datos["secciones"] and datos["secciones"][0]["pasos"] else 0,
                                  {"titulo": "Requieren atención", "tarjetas": tarjetas, "pasos": False})
    datos["total"] = datos["area"]["contador"] + sum(t["contador"] for t in tarjetas)
    return render(request, "tickets/area.html", datos)


# Pendientes que ya tienen su tarjeta en el área (no se repiten como tarjeta aparte)
PENDIENTES_CON_TARJETA = {"recepcionar", "programar", "visitas", "por_aprobar"}


@login_required
def area_pendientes(request, clave, grupo):
    """La lista de una tarjeta de pendientes del área (p. ej. «Visitas pasadas sin acta»), cada uno con su botón."""
    from . import menu
    from .context_processors import empresa

    contexto = empresa(request)
    datos = menu.tarjetas_area(contexto["menu"], clave)
    if datos is None:
        raise Http404("Esta área no está en su menú.")
    grupos = [g for g in agenda.pendientes_del_area(request.user, clave, [a["area"] for a in contexto["menu"]["areas"]])
              if g["clave"] == grupo]
    if not grupos:
        messages.info(request, "No hay pendientes de ese tipo: todo al día.")
        return redirect("area", clave=clave)
    return render(request, "tickets/area_pendientes.html", {"area": datos["area"], "grupo": grupos[0], "grupos": grupos})
