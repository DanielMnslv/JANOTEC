from datetime import timedelta
import json
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, JsonResponse
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from accounts.models import Empresa, Sede
from comercial import servicios as comercial
from cronograma import horas_validacion, viaticos as solicitudes_viaticos
from cronograma.forms import CierreHorasExtraForm, ReporteHorasExtraForm
from cronograma.models import Actividad, ReporteHorasExtra, SolicitudViaticos
from inventario.servicios import en_poder_de

from . import devoluciones, informe as informes, notificaciones
from .forms import InformeBorradorForm
from .models import ActaSoporte, InformeBorrador, Seguimiento, Ticket
from .permisos import actas_visibles, tickets_visibles
from .views import (
    _diligenciar_acta,
    _adjuntar_informe_aprobado, _confirmar_entrega_informe_cliente, _informe_abierto,
    _puede_diligenciar_acta, _puede_entregar_informe, _version_visita,
)


@never_cache
@require_GET
def visitas(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para consultar tus visitas."}, status=401)
    if not request.user.es_personal:
        return JsonResponse({"error": "Esta cuenta no tiene acceso al área técnica."}, status=403)

    visibles = tickets_visibles(request.user)
    tickets = visibles.filter(estado__in=Ticket.ESTADOS_ABIERTOS).order_by("-actualizado", "-pk")[:100]
    hoy = timezone.localdate()
    lunes = hoy - timedelta(days=hoy.weekday())
    actividades = Actividad.objects.filter(
        encargados=request.user, fecha__range=(lunes, lunes + timedelta(days=6)),
    ).filter(Q(ticket__isnull=True) | Q(ticket_id__in=visibles.values("pk"))).select_related("ticket")
    activos, insumos = en_poder_de(request.user)
    return JsonResponse({
        "nombre": request.user.get_full_name() or request.user.username,
        "usuario_id": request.user.pk,
        "cargo": request.user.cargo,
        "tipos_acta": ActaSoporte.ACTIVIDADES,
        "acta_sin_programar": True,
        "roles_horas_extras": dict(ReporteHorasExtra.Rol.choices),
        "horas_extras": _horas_propias(request.user, hoy),
        "viaticos": _viaticos_propios(request.user),
        "conceptos_viaticos": dict(SolicitudViaticos.CONCEPTOS),
        "actas_recientes": [{
            "numero": acta.numero,
            "fecha": timezone.localtime(acta.fecha).date().isoformat(),
            "cliente": acta.empresa.razon_social,
            "sede": str(acta.sede) if acta.sede_id else acta.sede_texto,
            "tecnico": acta.tecnico_texto or (str(acta.tecnico) if acta.tecnico_id else ""),
            "actividad": acta.actividad,
            "sistema": acta.sistema,
            "resultado": acta.get_resultado_display(),
            "diagnostico": acta.diagnostico,
            "observaciones": acta.observaciones,
        } for acta in actas_visibles(request.user).order_by("-fecha", "-pk")[:25]],
        "inventario": {
            "activos": [{"id": activo.pk, "placa": activo.placa, "nombre": activo.descripcion_corta}
                        for activo in activos],
            "insumos": [{"id": insumo.pk, "codigo": insumo.codigo, "nombre": insumo.descripcion,
                         "unidad": insumo.get_unidad_display(), "saldo": format(saldo.normalize(), "f")}
                        for insumo, saldo in insumos],
        },
        "hoy": hoy.isoformat(),
        "cronograma": [{
            "fecha": actividad.fecha.isoformat(),
            "inicio": actividad.hora_inicio.strftime("%H:%M"),
            "fin": actividad.hora_fin.strftime("%H:%M"),
            "cliente": actividad.cliente,
            "sede": actividad.sede,
            "actividad": actividad.actividad,
            "radicado": actividad.ticket.radicado if actividad.ticket else "",
            "insumos": actividad.insumos,
            "autorizacion": actividad.get_autorizacion_display() if actividad.ticket_id else "",
        } for actividad in actividades],
        "visitas": [{
            "radicado": ticket.radicado,
            "asunto": ticket.asunto,
            "cliente": ticket.empresa.razon_social,
            "sede": str(ticket.sede) if ticket.sede else "",
            "direccion": ticket.ubicacion,
            "estado": ticket.get_estado_display(),
            "descripcion": ticket.descripcion,
            "ciudad": (ticket.sede.ciudad if ticket.sede else "") or ticket.empresa.ciudad,
            "recibio": ticket.contacto_nombre,
            "version_acta": _version_visita(ticket) if _puede_diligenciar_acta(request.user, ticket) else "",
            "devoluciones": {tramo: info["a"] for tramo, info in devoluciones.opciones(ticket, request.user)},
            "informe": (_datos_informe(ticket, informes.vigente(ticket), request.user)
                        if _informe_abierto(ticket) and _puede_entregar_informe(request.user, ticket) else None),
        } for ticket in tickets],
    })


@never_cache
@require_http_methods(["POST"])
def devolver_ticket(request, radicado):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para devolver el ticket."}, status=401)
    if not request.user.es_personal or not request.user.es_interno:
        return JsonResponse({"error": "Esta cuenta no puede devolver tickets."}, status=403)
    tramo = request.POST.get("tramo", "")
    motivo = request.POST.get("motivo", "")
    with transaction.atomic():
        ticket = get_object_or_404(
            Ticket.objects.select_for_update().filter(pk__in=tickets_visibles(request.user).values("pk")),
            radicado=radicado,
        )
        try:
            devolucion = devoluciones.devolver(ticket, request.user, tramo, motivo)
        except ValidationError as error:
            return JsonResponse({"error": " ".join(error.messages)}, status=422)
    return JsonResponse({"id": devolucion.pk, "destino": devoluciones.INFO[tramo]["a"]})


@never_cache
@require_http_methods(["GET", "POST"])
def acta_sin_programar(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para diligenciar el acta."}, status=401)
    if not request.user.es_personal:
        return JsonResponse({"error": "Esta cuenta no puede diligenciar actas."}, status=403)
    empresas = Empresa.objects.filter(activa=True)
    if request.method == "GET":
        sedes = Prefetch("sedes", queryset=Sede.objects.filter(activa=True).order_by("nombre", "pk"))
        return JsonResponse({"clientes": [{
            "id": empresa.pk, "nombre": empresa.razon_social, "ciudad": empresa.ciudad,
            "sedes": [{"id": sede.pk, "nombre": sede.nombre, "ciudad": sede.ciudad}
                      for sede in empresa.sedes.all()],
        } for empresa in empresas.order_by("razon_social", "pk").prefetch_related(sedes)]})

    if request.session.get("actuar_como_original") or request.headers.get("X-Janotec-Usuario") != str(request.user.pk):
        return JsonResponse({"error": "Abra la cuenta que preparó el acta."}, status=403)
    try:
        envio = UUID(request.headers.get("X-Janotec-Envio", ""))
        empresa_id = int(request.POST.get("empresa", ""))
        sede_id = int(request.POST.get("sede", ""))
    except ValueError:
        return JsonResponse({"error": "Revise el identificador del envío, el cliente y la sede."}, status=422)
    if not (0 < empresa_id < 2**63 and 0 <= sede_id < 2**63):
        return JsonResponse({"error": "Seleccione un cliente y una sede válidos."}, status=422)

    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        acta = ActaSoporte.objects.filter(envio_campo=envio).first()
        if acta:
            if (acta.tecnico_id == request.user.pk and acta.ticket_id is None
                    and acta.empresa_id == empresa_id and (acta.sede_id or 0) == sede_id):
                return JsonResponse({"numero": acta.numero, "url": acta.get_absolute_url()})
            return JsonResponse({"error": "El identificador pertenece a otro envío."}, status=409)
        empresa = empresas.filter(pk=empresa_id).first()
        sede = empresa.sedes.filter(pk=sede_id, activa=True).first() if empresa and sede_id else None
        if empresa is None or (sede_id and sede is None):
            return JsonResponse({"error": "El cliente o la sede ya no está disponible. Actualice el catálogo."}, status=409)
        try:
            return _diligenciar_acta(request, empresa, sede, envio_campo=envio)
        except ValidationError as error:
            return JsonResponse({"error": " ".join(error.messages)}, status=422)


def _datos_viaticos(solicitud):
    return {
        "numero": solicitud.numero,
        "fecha": solicitud.fecha.isoformat(),
        "dias": solicitud.dias_texto,
        "destino": solicitud.destino,
        "radicado": solicitud.ticket.radicado if solicitud.ticket_id else "",
        "conceptos": solicitud.conceptos_texto,
        "estado": solicitud.get_estado_display(),
    }


def _viaticos_propios(usuario):
    solicitudes = SolicitudViaticos.objects.filter(
        Q(solicitada_por=usuario) | Q(actividad__encargados=usuario, para_tecnicos=True),
    ).select_related("ticket", "actividad").distinct().order_by("-fecha", "-pk")[:60]
    return [_datos_viaticos(solicitud) for solicitud in solicitudes]


@never_cache
@require_http_methods(["GET", "POST"])
def viaticos(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para consultar tus viáticos."}, status=401)
    if not request.user.es_personal:
        return JsonResponse({"error": "Esta cuenta no tiene acceso al área técnica."}, status=403)
    if request.method == "GET":
        return JsonResponse({"viaticos": _viaticos_propios(request.user)})
    if request.session.get("actuar_como_original"):
        return JsonResponse({"error": "Usa tu propia cuenta para solicitar viáticos."}, status=403)
    try:
        datos = json.loads(request.body)
        if not isinstance(datos, dict) or not all(isinstance(v, (str, bool)) for v in datos.values()):
            raise ValueError
        envio = UUID(str(datos.get("envio", "")))
    except (ValueError, UnicodeError):
        return JsonResponse({"error": "Los datos de viáticos no tienen un formato válido."}, status=400)

    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        existente = SolicitudViaticos.objects.filter(envio_movil=envio).first()
        if existente:
            if existente.solicitada_por_id != request.user.pk:
                return JsonResponse({"error": "El identificador pertenece a otra solicitud."}, status=409)
            return JsonResponse(_datos_viaticos(existente))
        radicado = str(datos.get("radicado", "")).strip()
        ticket = get_object_or_404(tickets_visibles(request.user), radicado=radicado) if radicado else None
        form = solicitudes_viaticos.SolicitudViaticosForm(datos)
        if not form.is_valid():
            return JsonResponse({"error": "Revisa los datos de la solicitud.", "campos": form.errors}, status=422)
        solicitud = form.save(commit=False)
        solicitud.ticket, solicitud.solicitada_por, solicitud.envio_movil = ticket, request.user, envio
        solicitud.save()
        transaction.on_commit(lambda: solicitudes_viaticos.avisar(solicitud), robust=True)
        return JsonResponse(_datos_viaticos(solicitud))


def _datos_horas(reporte):
    return {
        "id": reporte.pk,
        "fecha": reporte.fecha.isoformat(),
        "cliente": reporte.cliente,
        "rol": reporte.rol_corto,
        "inicio": reporte.hora_salida.strftime("%H:%M"),
        "fin": reporte.hora_llegada.strftime("%H:%M") if reporte.hora_llegada else "",
        "duracion": reporte.duracion,
        "estado": reporte.get_validacion_display(),
        "abierto": reporte.abierto,
        "envio": str(reporte.envio_movil or ""),
        "con_ubicacion": reporte.lat_salida is not None and (reporte.abierto or reporte.lat_llegada is not None),
    }


def _horas_propias(usuario, hoy):
    """Las horas del mes y las que siguen abiertas (aunque hayan empezado el mes anterior), para registrar su fin."""
    reportes = ReporteHorasExtra.objects.filter(colaborador=usuario).filter(
        Q(fecha__year=hoy.year, fecha__month=hoy.month) | Q(hora_llegada__isnull=True))
    return [_datos_horas(reporte) for reporte in reportes]


# Un momento tomado en el celular y enviado en menos de este tiempo cuenta como registrado «en el momento»
# (hora del servidor); si llegó después (el celular estaba sin señal), queda como tardío con la hora del celular.
ESPERA_EN_EL_MOMENTO = timedelta(minutes=10)


class HoraCelularAdelantada(ValueError):
    """El reloj del celular va más de 10 minutos adelante del servidor."""


def _hora_del_celular(texto, ahora):
    """(en_el_momento, fecha_hora local) del momento que tomó el celular; ValueError si no es una hora válida."""
    from datetime import datetime

    capturado = datetime.fromisoformat(texto)
    if timezone.is_naive(capturado):
        capturado = timezone.make_aware(capturado)
    capturado = timezone.localtime(capturado).replace(second=0, microsecond=0)
    if capturado - ahora > ESPERA_EN_EL_MOMENTO:
        raise HoraCelularAdelantada("La hora del celular está adelantada; corrígela en los ajustes del teléfono.")
    if ahora - capturado <= ESPERA_EN_EL_MOMENTO:
        return True, ahora.replace(second=0, microsecond=0)
    return False, capturado


def _momento_movil(request):
    """Inicio o fin de horas extras tomado en el celular con foto y ubicación (como en la web «en el momento»).

    Campos (multipart): ``momento`` («inicio» o «fin»), ``envio`` (UUID del inicio, para no duplicar reintentos),
    ``capturado`` (fecha y hora ISO del celular), ``foto``, ``lat``/``lon``/``precision`` y, según el momento,
    ``rol`` y ``cliente`` (inicio) o ``inicio`` (UUID del inicio) / ``reporte`` (id del inicio hecho en la web).
    Si el celular lo envía más de 10 minutos después (sin señal), se guarda con la hora del celular como tardío y
    con el motivo automático; así queda por validar en vez de verificado."""
    datos = request.POST
    momento = datos.get("momento")
    ahora = timezone.localtime()
    try:
        envio = UUID(datos.get("envio", ""))
        en_el_momento, cuando = _hora_del_celular(datos.get("capturado", ""), ahora)
    except HoraCelularAdelantada as error:
        return JsonResponse({"error": str(error)}, status=422)
    except ValueError:
        return JsonResponse({"error": "Los datos de horas extras no tienen un formato válido."}, status=400)
    if momento not in ("inicio", "fin"):
        return JsonResponse({"error": "Indica si es el inicio o el fin de las horas extras."}, status=400)
    ubicacion = horas_validacion.leer_ubicacion(datos)
    motivo = (f"Registrado sin señal en el celular a las {cuando:%H:%M} del {cuando:%d/%m/%Y}; "
              f"llegó a JANOTEC a las {ahora:%H:%M}.")
    columna = "salida" if momento == "inicio" else "llegada"
    archivos = {f"evidencia_{columna}": request.FILES["foto"]} if "foto" in request.FILES else {}
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if momento == "inicio":
            existente = ReporteHorasExtra.objects.filter(envio_movil=envio).first()
            if existente:
                if existente.colaborador_id != request.user.pk:
                    return JsonResponse({"error": "El identificador pertenece a otro reporte."}, status=409)
                return JsonResponse(_datos_horas(existente))
            campos = {"rol": datos.get("rol", ""), "cliente": datos.get("cliente", "")}
            if not en_el_momento:
                campos.update(fecha=cuando.date().isoformat(), hora_salida=cuando.strftime("%H:%M"), motivo=motivo)
            form = ReporteHorasExtraForm(campos, archivos, usuario=request.user, tardio=not en_el_momento)
            if "colaborador" in form.fields:  # quien gestiona las horas registra aquí solo las suyas
                del form.fields["colaborador"]
            if not form.is_valid():
                return JsonResponse({"error": "Revisa el inicio de las horas extras.", "campos": form.errors}, status=422)
            reporte = form.save(commit=False)
            reporte.colaborador = reporte.registrado_por = request.user
            reporte.envio_movil = envio
            if en_el_momento:
                reporte.fecha, reporte.hora_salida = cuando.date(), cuando.time()
            else:
                reporte.salida_tardia, reporte.motivo_salida = True, motivo
        else:
            numero = datos.get("reporte", "")
            if numero and not numero.isdigit():
                reporte = None
            else:  # el inicio hecho en la web llega por su número; el del celular, por su identificador
                filtro = Q(pk=int(numero)) if numero else Q(envio_movil=envio)
                reporte = ReporteHorasExtra.objects.filter(filtro, colaborador=request.user).first()
            if reporte is None:
                return JsonResponse({"error": "No se encontró el inicio de estas horas extras."}, status=409)
            if not reporte.abierto:  # reintento de un fin que ya llegó
                return JsonResponse(_datos_horas(reporte))
            campos = {} if en_el_momento else {"hora_llegada": cuando.strftime("%H:%M"), "motivo": motivo}
            form = CierreHorasExtraForm(campos, archivos, instance=reporte, tardio=not en_el_momento)
            if not form.is_valid():
                return JsonResponse({"error": "Revisa el fin de las horas extras.", "campos": form.errors}, status=422)
            reporte = form.save(commit=False)
            reporte.cerrado_en, reporte.cerrado_por = timezone.now(), request.user
            if en_el_momento:
                reporte.hora_llegada = cuando.time()
            else:
                reporte.llegada_tardia, reporte.motivo_llegada = True, motivo
        horas_validacion.registrar_ubicacion(reporte, columna, ubicacion)
        horas_validacion.actualizar_estado(reporte)
        reporte.save()
        return JsonResponse(_datos_horas(reporte))


@never_cache
@require_http_methods(["GET", "POST"])
def horas_extras(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para consultar tus horas extras."}, status=401)
    if not request.user.es_personal:
        return JsonResponse({"error": "Esta cuenta no tiene acceso al área técnica."}, status=403)
    if request.method == "GET":
        return JsonResponse({"horas_extras": _horas_propias(request.user, timezone.localdate())})
    if request.session.get("actuar_como_original"):
        return JsonResponse({"error": "Usa tu propia cuenta para registrar tus horas."}, status=403)
    if request.content_type == "multipart/form-data":  # inicio o fin en el momento, con foto y ubicación
        return _momento_movil(request)
    try:
        datos = json.loads(request.body)
        if not isinstance(datos, dict) or not all(isinstance(v, str) for v in datos.values()):
            raise ValueError
        envio = UUID(datos.get("envio", ""))
    except (ValueError, UnicodeError):
        return JsonResponse({"error": "Los datos de horas extras no tienen un formato válido."}, status=400)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        existente = ReporteHorasExtra.objects.filter(envio_movil=envio).first()
        if existente:
            if existente.colaborador_id != request.user.pk:
                return JsonResponse({"error": "El identificador pertenece a otro reporte."}, status=409)
            return JsonResponse(_datos_horas(existente))
        datos_inicio = {campo: datos.get(campo, "") for campo in ("fecha", "hora_salida", "rol", "cliente", "motivo")}
        datos_inicio["colaborador"] = request.user.pk
        inicio = ReporteHorasExtraForm(datos_inicio, usuario=request.user, tardio=True)
        if not inicio.is_valid():
            return JsonResponse({"error": "Revisa el inicio de las horas extras.", "campos": inicio.errors}, status=422)
        reporte = inicio.save(commit=False)
        if not datos.get("hora_llegada"):
            return JsonResponse({"error": "Escribe la hora real de fin."}, status=422)
        fin = CierreHorasExtraForm({"hora_llegada": datos["hora_llegada"], "motivo": datos_inicio["motivo"]},
                                   instance=reporte, tardio=True)
        if not fin.is_valid():
            return JsonResponse({"error": "Revisa el fin de las horas extras.", "campos": fin.errors}, status=422)
        reporte = fin.save(commit=False)
        fecha_fin = reporte.fecha + timedelta(days=reporte.hora_llegada < reporte.hora_salida)
        error = horas_validacion.hora_valida_tardia(fecha_fin, reporte.hora_llegada)
        if error:
            return JsonResponse({"error": f"Hora de fin: {error}"}, status=422)
        reporte.colaborador = reporte.registrado_por = reporte.cerrado_por = request.user
        reporte.cerrado_en = timezone.now()
        reporte.salida_tardia = reporte.llegada_tardia = True
        reporte.motivo_salida = reporte.motivo_llegada = inicio.cleaned_data["motivo"].strip()
        reporte.validacion = ReporteHorasExtra.Validacion.POR_VALIDAR
        reporte.envio_movil = envio
        reporte.save()
        return JsonResponse(_datos_horas(reporte))


def _datos_informe(ticket, borrador, usuario):
    entrega_aprobada = bool(ticket.estado == Ticket.Estado.INFORME and borrador
                           and borrador.aprobado and borrador.archivo
                           and _puede_entregar_informe(usuario, ticket))
    if borrador:
        campos = {nombre: getattr(borrador, nombre) for nombre in InformeBorradorForm.Meta.fields}
        version = f"{borrador.pk}:{borrador.actualizado.isoformat()}"
        estado = "En revisión del coordinador" if borrador.listo_para_revisar else borrador.get_estado_display()
        editable = borrador.estado == InformeBorrador.Estado.BORRADOR
    else:
        campos = {"destinatario": ticket.empresa.razon_social, "asunto": ticket.asunto}
        version = f"nuevo:{ticket.actualizado.isoformat()}"
        estado = "Por elaborar"
        editable = True
    return {
        "ruta": reverse("movil_informe", args=[ticket.radicado]),
        "version": version,
        "estado": estado,
        "pdf_aprobado": bool(borrador and borrador.aprobado and borrador.archivo),
        "editable": editable,
        # Coordinador TIC: lo envía a dirección; quien lo redacta: lo pasa a revisión del coordinador
        "puede_enviar_revision": editable and usuario.es_supervisor and not usuario.es_direccion and (
            usuario.revisa_informes or not (borrador and borrador.listo_para_revisar)),
        "puede_decidir_revision": bool(usuario.es_direccion and borrador and borrador.en_revision),
        "puede_entregar_cliente": entrega_aprobada,
        "puede_pasar_administrativa": entrega_aprobada and bool(borrador.suministros.strip() or borrador.servicios.strip()),
        "campos": campos,
    }


@never_cache
@require_GET
def informe_pdf(request, radicado):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para consultar el PDF."}, status=401)
    if not request.user.es_personal:
        return JsonResponse({"error": "Esta cuenta no tiene acceso al área técnica."}, status=403)
    ticket = get_object_or_404(tickets_visibles(request.user), radicado=radicado)
    if not _puede_entregar_informe(request.user, ticket):
        return JsonResponse({"error": "La cuenta no puede consultar este informe."}, status=403)
    borrador = informes.vigente(ticket)
    actual = _datos_informe(ticket, borrador, request.user)
    if not actual["pdf_aprobado"] or request.GET.get("version") != actual["version"]:
        return JsonResponse({"error": "El informe aprobado cambió o todavía no está disponible."}, status=409)
    try:
        archivo = borrador.archivo.open("rb")
    except FileNotFoundError:
        return JsonResponse({"error": "No se encontró el PDF aprobado."}, status=404)
    return FileResponse(archivo, filename=f"Informe_{ticket.radicado}.pdf", content_type="application/pdf")


@never_cache
@require_http_methods(["GET", "POST"])
def informe(request, radicado):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Inicia sesión para consultar el informe."}, status=401)
    if not request.user.es_personal:
        return JsonResponse({"error": "Esta cuenta no tiene acceso al área técnica."}, status=403)
    ticket = get_object_or_404(tickets_visibles(request.user), radicado=radicado)
    if not _puede_entregar_informe(request.user, ticket):
        return JsonResponse({"error": "La cuenta no puede trabajar este informe."}, status=403)
    if request.method == "GET":
        if not _informe_abierto(ticket):
            return JsonResponse({"error": "El ticket no está en elaboración de informe."}, status=409)
        return JsonResponse(_datos_informe(ticket, informes.vigente(ticket), request.user))
    try:
        datos = json.loads(request.body)
        if not isinstance(datos, dict):
            raise ValueError
        accion = datos.get("accion", "guardar")
        if accion not in ("guardar", "enviar_revision", "aprobar", "devolver", "entregar_cliente", "pasar_administrativa"):
            raise ValueError
        es_decision = accion in ("aprobar", "devolver")
        entrega = accion in ("entregar_cliente", "pasar_administrativa")
        campos = datos.get("campos", {} if es_decision or entrega else None)
        motivo = datos.get("motivo", "")
        if not isinstance(campos, dict) or any(not isinstance(valor, str) for valor in campos.values()) or not isinstance(motivo, str):
            raise ValueError
    except (ValueError, UnicodeError):
        return JsonResponse({"error": "El formato del informe no es válido."}, status=400)
    enviar_revision = accion == "enviar_revision"
    if es_decision and not request.user.es_direccion:
        return JsonResponse({"error": "Solo Dirección puede aprobar o devolver informes."}, status=403)
    if enviar_revision and (not request.user.es_supervisor or request.user.es_direccion):
        return JsonResponse({"error": "Solo coordinación puede enviar el informe a revisión."}, status=403)
    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
        if entrega:
            return _entregar_informe(request.user, ticket, datos.get("version"), motivo.strip(),
                                     a_administrativa=accion == "pasar_administrativa")
        if not _informe_abierto(ticket) or not _puede_entregar_informe(request.user, ticket):
            return JsonResponse({"error": "Cambió el estado o la asignación del informe."}, status=409)
        borrador = ticket.informes_borrador.select_for_update().first()
        actual = _datos_informe(ticket, borrador, request.user)
        if es_decision:
            return _decidir_revision(request.user, ticket, borrador, actual, accion, datos.get("version"), motivo.strip())
        form = InformeBorradorForm(campos, instance=borrador)
        if enviar_revision and borrador and borrador.en_revision:
            if form.is_valid() and form.cleaned_data == actual["campos"]:
                return JsonResponse(actual)
        if not actual["editable"]:
            return JsonResponse({"error": "El informe está aprobado o en revisión."}, status=409)
        if not form.is_valid():
            return JsonResponse({"error": "Revisa los campos del informe.", "campos": form.errors}, status=422)
        if datos.get("version") != actual["version"]:
            if not enviar_revision and borrador and form.cleaned_data == actual["campos"]:
                return JsonResponse(actual)
            return JsonResponse({"error": "El borrador cambió en JANOTEC. Revisa la versión del servidor antes de reemplazarla."},
                                status=409)
        tipo = borrador.tipo if borrador else informes.tipo_sugerido(ticket)
        if enviar_revision and tipo == InformeBorrador.Tipo.ESTUDIO and not (
            form.cleaned_data["suministros"].strip() or form.cleaned_data["servicios"].strip()
        ):
            return JsonResponse({"error": "Agrega los equipos, materiales o servicios requeridos antes de enviar."}, status=422)
        if borrador is None:
            if tipo != InformeBorrador.Tipo.ESTUDIO and not ticket.actas.exists():
                return JsonResponse({"error": "Registra primero el acta de la visita."}, status=409)
            borrador = informes.generar(ticket, request.user, tipo=tipo)
            form.instance = borrador
            for nombre, valor in form.cleaned_data.items():
                setattr(borrador, nombre, valor)
        borrador = form.save()
        if enviar_revision and request.user.revisa_informes:
            informes.enviar_a_direccion(borrador, request.user, notificar=False)
            transaction.on_commit(lambda: notificaciones.informe_para_aprobar(borrador, request.user), robust=True)
        elif enviar_revision and not borrador.listo_para_revisar:
            informes.pasar_a_revision(borrador, request.user, notificar=False)
            transaction.on_commit(lambda: notificaciones.informe_para_revisar(borrador, request.user), robust=True)
        return JsonResponse(_datos_informe(ticket, borrador, request.user))


def _decidir_revision(usuario, ticket, borrador, actual, accion, version, motivo):
    if not actual["puede_decidir_revision"] or version != actual["version"]:
        return JsonResponse({"error": "La versión o el estado del informe cambió. Actualiza los tickets y revisa el informe."},
                            status=409)
    if accion == "devolver":
        if not 5 <= len(motivo) <= 1000:
            return JsonResponse({"error": "Escribe qué debe corregirse (entre 5 y 1000 caracteres)."}, status=422)
        informes.devolver(borrador, usuario, motivo, notificar=False)
        transaction.on_commit(lambda: notificaciones.informe_revisado(
            borrador, usuario, aprobado=False, motivo=motivo), robust=True)
    else:
        if borrador.es_estudio and not (borrador.suministros.strip() or borrador.servicios.strip()):
            return JsonResponse({"error": "El informe necesita equipos, materiales o servicios requeridos."}, status=422)
        informes.aprobar(borrador, usuario)
        Seguimiento.objects.create(ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
                                   mensaje="Aprobó el informe técnico y lo pasó a limpio: ya se puede entregar.")
        transaction.on_commit(lambda: notificaciones.informe_revisado(borrador, usuario, aprobado=True), robust=True)
    return JsonResponse(_datos_informe(ticket, borrador, usuario))


def _entregar_informe(usuario, ticket, version, nota, *, a_administrativa):
    if not _puede_entregar_informe(usuario, ticket):
        return JsonResponse({"error": "La cuenta no puede entregar este informe."}, status=403)
    if ticket.estado != Ticket.Estado.INFORME:
        return JsonResponse({"error": "El ticket ya no está en elaboración de informe. Actualiza el ticket para comprobar su entrega."},
                            status=409)
    borrador = ticket.informes_borrador.select_for_update().first()
    actual = _datos_informe(ticket, borrador, usuario)
    if not actual["puede_entregar_cliente"] or actual["version"] != version:
        return JsonResponse({"error": "El PDF aprobado cambió o no está disponible. Actualiza el ticket y revisa el informe."},
                            status=409)
    if len(nota) > 1000:
        return JsonResponse({"error": "La nota de entrega debe tener hasta 1000 caracteres."}, status=422)
    if a_administrativa and not actual["puede_pasar_administrativa"]:
        return JsonResponse({"error": "El informe aprobado debe incluir materiales, equipos o servicios para la propuesta."},
                            status=422)
    seguimiento = Seguimiento.objects.create(
        ticket=ticket, autor=usuario, tipo=(Seguimiento.Tipo.NOTA_INTERNA if a_administrativa else Seguimiento.Tipo.COMENTARIO),
        interno=a_administrativa,
        mensaje=f"Informe técnico: {nota}" if nota else "Informe técnico entregado.",
    )
    _adjuntar_informe_aprobado(ticket, seguimiento, borrador, usuario)
    if a_administrativa:
        comercial.pasar_a_propuesta(ticket, usuario, nota or "Ver el informe técnico adjunto.",
                                     servicios=borrador.servicios.strip(), materiales=borrador.materiales_para_comercial(),
                                     notificar_al_confirmar=True)
    else:
        estado = _confirmar_entrega_informe_cliente(ticket, usuario)
        transaction.on_commit(lambda: notificaciones.actualizacion_para_cliente(ticket, estado), robust=True)
    actual.update({"puede_entregar_cliente": False, "puede_pasar_administrativa": False,
                   "entregado_cliente": not a_administrativa, "pasado_administrativa": a_administrativa,
                   "estado_ticket": ticket.get_estado_display()})
    return JsonResponse(actual)
