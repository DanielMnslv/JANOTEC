import json
from datetime import date, timedelta
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.models import Usuario
from tickets.models import Ticket
from tickets.permisos import personal_requerido, supervisor_requerido, tickets_visibles

from . import herramientas, semanal, servicios, viaticos
from .forms import (
    ActividadForm, ConfiguracionEnvioForm, ContactoForm, DocumentoForm, ImportarForm, tecnicos_queryset,
)
from .models import (Actividad, ConfiguracionEnvio, Contacto, DocumentoPersonal, EnlaceCronograma, ProgramacionSemana,
                     SolicitudViaticos)

DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _lunes(request):
    try:
        dia = date.fromisoformat(request.GET.get("d", ""))
    except ValueError:
        dia = timezone.localdate()
    return Actividad.lunes_de(dia)


def _url_semana(dia):
    return f"{reverse('cronograma:semana')}?d={Actividad.lunes_de(dia):%Y-%m-%d}"


# --- Paso 3: cronograma semanal -------------------------------------------------------
def _contactos_por_persona():
    """Botones «+ contacto» de «Notificar a»: uno por persona aunque tenga varios correos en el Directorio
    (14/12/2026: Pedro Martínez salía dos veces, con p.martinez@ y sst@janotec.app); el botón agrega todos."""
    personas = {}
    for c in Contacto.objects.filter(activo=True).exclude(email="").exclude(tipo=Contacto.Tipo.VEHICULOS).order_by("nombre", "pk"):
        p = personas.setdefault(c.nombre.strip().lower(), {"nombre": c.nombre, "correos": []})
        if c.email.lower() not in [x.lower() for x in p["correos"]]:
            p["correos"].append(c.email)
    from accounts.models import Usuario

    principales = {e.lower() for e in Usuario.objects.filter(is_active=True).exclude(email="").values_list("email", flat=True)}
    for p in personas.values():  # primero el correo con que la persona usa la plataforma (23/12/2026: Pedro, sst@)
        p["correos"].sort(key=lambda c: c.lower() not in principales)
    return [{"nombre": p["nombre"], "email": " ; ".join(p["correos"])} for p in personas.values()]


@login_required
@personal_requerido
def semana(request):
    """El coordinador arma la semana arrastrando los tickets recepcionados; el técnico ve sus visitas."""
    lunes = _lunes(request)
    domingo = lunes + timedelta(days=6)
    actividades = (Actividad.objects.filter(Actividad.q_entre(lunes, domingo))
                   .select_related("ticket", "ticket__empresa", "solicitud_viaticos").prefetch_related("encargados"))
    editable = request.user.es_supervisor
    if not editable:
        actividades = actividades.filter(encargados=request.user).distinct()
    unicas = list(actividades)
    # Una visita de varios días aparece en cada uno de sus días (10/12/2026)
    por_dia = {lunes + timedelta(days=i): [] for i in range(7)}
    for a in semanal.por_dias(unicas, lunes, domingo):
        por_dia[a.dia].append(a)
    dias = [{"fecha": f, "nombre": DIAS[i], "actividades": lista, "hoy": f == timezone.localdate()}
            for i, (f, lista) in enumerate(por_dia.items()) if i < 6 or lista]
    contexto = {"lunes": lunes, "domingo": domingo, "dias": dias, "editable": editable, "pestana": "cronograma",
                "vista": "tablero" if request.GET.get("vista") == "tablero" else "tabla",  # la tabla por defecto: se ve toda la información
                "contactos_dir": _contactos_por_persona(),
                "todas": [a for d in dias for a in d["actividades"]],
                "anterior": lunes - timedelta(days=7), "siguiente": lunes + timedelta(days=7),
                "total": len(unicas),
                "en_rojo": sum(1 for a in unicas if a.en_rojo)}
    if editable:
        from inventario.servicios import catalogo_planeacion
        contexto["catalogo_inventario"] = catalogo_planeacion()
        programables = (tickets_visibles(request.user).filter(area=Ticket.Area.TECNICA,
                                                              estado__in=Ticket.ESTADOS_PROGRAMABLES)
                        .select_related("ficha").prefetch_related("rangos_no_disponible", "aplazamientos")
                        .order_by("-prioridad", "creado"))
        for t in programables:  # 1.ª visita o instalación (y si bodega ya entregó el material)
            t.clase_visita = Actividad.clase_visita(t)
            if t.clase_visita == "instalacion":
                from inventario.solicitudes import material_para_instalacion
                t.material = material_para_instalacion(t)
        # 18/12/2026: lo que reportó la central de monitoreo y aún no tiene ticket (y, en cada ticket, si su sede
        # también tiene novedades: así se resuelven en la misma visita)
        from buzon.monitoreo import para_cronograma
        contexto["monitoreo"] = [g for g in para_cronograma(programables) if g.sin_ticket] if request.user.es_coordinador else []
        # Lo que se llena solo al soltar el ticket en un día (cliente, sede, actividad, tipo, notificar a…)
        valores = {t.pk: dict(Actividad.valores_desde_ticket(t), radicado=t.radicado,
                              jornada=t.get_jornada_display(),
                              restricciones=t.resumen_no_disponible + (f" · {t.restricciones}" if t.restricciones else ""))
                   for t in programables}
        campos = ["fecha", "fecha_hasta", "hora_inicio", "hora_fin", "cliente", "sede", "actividad", "tipo", "linea", "insumos",
                  "notificar_a", "trabajo_alturas", "horario_confirmado", "sst", "sst_persona", "sst_trabajo", "sst_duracion", "vehiculo"]
        actividades_json = {}
        for a in unicas:
            datos = {c: getattr(a, c) for c in campos}
            datos.update(fecha=a.fecha.isoformat(), fecha_hasta=a.fecha_hasta.isoformat() if a.varios_dias else "",
                         hora_inicio=a.hora_inicio.strftime("%H:%M"),
                         hora_fin=a.hora_fin.strftime("%H:%M"), ticket=a.ticket_id or "",
                         radicado=a.ticket.radicado if a.ticket else "",
                         encargados=[u.pk for u in a.encargados.all()], bodega=a.material_de_bodega is not None,
                         vehiculo_placa=a.vehiculo_placa, vehiculo_conductor=a.vehiculo_conductor_id or "",
                         vehiculo_hora_salida=a.vehiculo_hora_salida.strftime("%H:%M") if a.vehiculo_hora_salida else "",
                         vehiculo_hasta=a.vehiculo_hasta.isoformat() if a.vehiculo_hasta else "",
                         **viaticos.campos_actividad(getattr(a, "solicitud_viaticos", None)))
            actividades_json[a.pk] = datos
        cambio = semanal.cambios(lunes)
        contexto["cambios_pendientes"] = bool(cambio and cambio["hay"])
        contexto["publicada"] = cambio["publicacion"] if cambio else None
        contexto.update(programables=programables, valores_tickets=valores, valores_actividades=actividades_json,
                        form=ActividadForm(), forzar=request.GET.get("forzar", ""),
                        # Si al guardar faltó algo, la ventana se vuelve a abrir con lo diligenciado y los errores
                        programacion_fallida=request.session.pop("programacion_fallida", None))
    return render(request, "cronograma/semana.html", contexto)


def _volver(actividad):
    return redirect(_url_semana(actividad.fecha))


@login_required
@supervisor_requerido
@require_POST
def guardar(request, pk=None):
    """Crea (al soltar un ticket o con «Agregar actividad») o edita una actividad."""
    actividad = get_object_or_404(Actividad, pk=pk) if pk else None
    anterior = (actividad.fecha, actividad.hora_inicio, actividad.hora_fin) if actividad else None
    tecnicos_antes = list(actividad.tecnicos()) if actividad else []
    form = ActividadForm(request.POST, instance=actividad)
    if not form.is_valid():
        # 09/12/2026: no se pierde lo diligenciado. La ventana se vuelve a abrir con todo lo escrito y lo que falta
        # marcado arriba (antes se recargaba la página vacía y el error quedaba arriba, fácil de no ver).
        errores = []
        for campo, lista in form.errors.items():
            for e in lista:
                etiqueta = form.fields[campo].label if campo in form.fields else ""
                errores.append(f"{etiqueta[:1].upper() + etiqueta[1:]}: {e}" if etiqueta else e)
        request.session["programacion_fallida"] = {
            "action": request.path, "pk": pk or "", "errores": errores, "campos": list(form.errors),
            "datos": {k: request.POST.getlist(k) for k in request.POST if k != "csrfmiddlewaretoken"}}
        messages.error(request, "No se guardó la programación (lo diligenciado sigue en la ventana): " + " · ".join(errores))
        try:
            return redirect(_url_semana(date.fromisoformat(request.POST.get("fecha", ""))))
        except ValueError:
            return redirect("cronograma:semana")
    with transaction.atomic():
        actividad = form.save(commit=False)
        if not actividad.pk:
            actividad.creado_por = request.user
        actividad.save()
        form.save_m2m()
        antes = getattr(SolicitudViaticos.objects.filter(actividad=actividad).first(), "estado", None)
        solicitud = viaticos.desde_actividad(actividad, form.cleaned_data, request.user)
        servicios.guardar(actividad, request.user, horario_anterior=anterior, tecnicos_antes=tecnicos_antes)
    if solicitud and solicitud.estado == SolicitudViaticos.Estado.PENDIENTE and antes != solicitud.estado:
        messages.info(request, f"Viáticos {solicitud.numero} enviados a financiera.")
    if actividad.choque:
        messages.error(request, f"¡Atención! {actividad.cliente}: {actividad.choque} La actividad quedó resaltada en rojo.")
    elif not actividad.correos and not actividad.es_interna:
        messages.warning(request, f"{actividad.cliente}: sin correo para notificar; la actividad quedó en rojo.")
    else:
        messages.success(request, f"Actividad guardada: {actividad.cliente} · {servicios.cuando(actividad)}.")
    for aviso in getattr(form, "avisos_pico_placa", []):
        messages.warning(request, f"Pico y placa: {aviso}")
    if actividad.vehiculo and not servicios.correo_vehiculos():
        messages.warning(request, "Esta visita requiere vehículo, pero no hay a quién pedirlo: agregue el correo de quien "
                                  "asigna los vehículos en Cronograma → Directorio (tipo «Vehículos»).")
    elif actividad.vehiculo:
        messages.info(request, f"Solicitud del vehículo {actividad.vehiculo_placa} enviada a {servicios.correo_vehiculos()}.")
    if actividad.sst and not servicios.correo_sst():
        messages.warning(request, "Esta visita requiere acompañamiento SST, pero el área SST no tiene correo: agréguelo en "
                                  "Cronograma → Directorio o la solicitud no le llegará a nadie.")
    return _volver(actividad)


@login_required
@supervisor_requerido
@require_POST
def mover(request, pk):
    """Arrastrar una actividad a otro día (se responde en JSON para avisar el cruce de inmediato)."""
    actividad = get_object_or_404(Actividad, pk=pk)
    try:
        nueva = date.fromisoformat(json.loads(request.body or "{}").get("fecha", ""))
    except (ValueError, AttributeError):
        return JsonResponse({"ok": False, "error": "Fecha inválida"}, status=400)
    anterior = (actividad.fecha, actividad.hora_inicio, actividad.hora_fin)
    if actividad.varios_dias:  # se corre la visita completa, con todos sus días
        actividad.fecha_hasta += nueva - actividad.fecha
    actividad.fecha = nueva
    servicios.guardar(actividad, request.user, horario_anterior=anterior)
    return JsonResponse({"ok": True, "choque": actividad.choque, "rojo": actividad.en_rojo,
                         "reenviar": anterior[0] != nueva and actividad.autorizacion == Actividad.Autorizacion.SIN_ENVIAR})


@login_required
@supervisor_requerido
@require_POST
def eliminar(request, pk):
    actividad = get_object_or_404(Actividad, pk=pk)
    fecha = actividad.fecha
    servicios.quitar(actividad, request.user)
    messages.info(request, "Actividad retirada del cronograma.")
    return redirect(_url_semana(fecha))


@login_required
@supervisor_requerido
@require_POST
def enviar_autorizacion(request, pk):
    actividad = get_object_or_404(Actividad.objects.prefetch_related("encargados"), pk=pk)
    if actividad.es_interna:
        messages.error(request, "Es una actividad interna: no se le envía autorización a ningún cliente.")
        return _volver(actividad)
    if not actividad.correos:
        messages.error(request, "Agregue al menos un correo en «Notificar a» para enviar la autorización.")
        return _volver(actividad)
    _, problemas = servicios.documentos_para(actividad)
    if problemas and not request.POST.get("forzar"):
        messages.error(request, "Antes de enviar la autorización revise los documentos de los técnicos: "
                                + " ".join(problemas) + " Actualícelos en «Documentos del personal» o envíe de todas formas.")
        return redirect(f"{_url_semana(actividad.fecha)}&forzar={actividad.pk}")
    try:
        servicios.enviar_autorizacion(actividad, request.user)
    except Exception:  # noqa: BLE001
        servicios.log.exception("No se pudo enviar la autorización de la actividad %s", actividad.pk)
        messages.error(request, "No se pudo enviar el correo. Verifique la configuración de correo e intente de nuevo.")
        return _volver(actividad)
    messages.success(request, f"Autorización de ingreso enviada a {', '.join(actividad.correos)}.")
    return _volver(actividad)


# --- Respuesta del cliente desde el correo (sin iniciar sesión) ---------------------------
def _es_personal(usuario):
    return usuario.is_authenticated and (usuario.is_superuser or usuario.rol != "cliente")


def autorizacion(request, token):
    """Los botones del correo abren esta página. Como en la propuesta, «Aceptar» queda registrado con el solo clic:
    la página se envía sola con JavaScript, así los antivirus del correo (que abren los enlaces sin ejecutar la
    página) no aceptan por el cliente. «Rechazar» abre la página para que diga por qué (opcional) y confirme.
    El correo y el nombre de quien responde son opcionales: si solo hay un correo notificado, queda ese.
    """
    actividad = servicios.actividad_de_token(token)
    if actividad is None:
        return render(request, "cronograma/autorizacion.html", {"invalido": True}, status=404)
    correos = actividad.correos
    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion in ("aceptar", "rechazar"):
            correo = request.POST.get("correo", "").strip() or (correos[0] if len(correos) == 1 else "")
            servicios.responder_autorizacion(actividad, accion == "aceptar", request.POST.get("motivo", "").strip(),
                                             correo=correo, nombre=request.POST.get("nombre", "").strip())
            return render(request, "cronograma/autorizacion.html", {"a": actividad, "respondida": True,
                                                                    "cuando": servicios.cuando(actividad)})
    elegida = request.POST.get("accion") or request.GET.get("r", "")
    return render(request, "cronograma/autorizacion.html", {
        "a": actividad, "cuando": servicios.cuando(actividad), "tecnicos": actividad.tecnicos(),
        "elegida": elegida, "correos": correos,
        "correo_elegido": request.POST.get("correo", "") or (correos[0] if len(correos) == 1 else ""),
        "nombre": request.POST.get("nombre", ""),
        # «Aceptar» desde el correo se registra con el clic (salvo que ya la hubiera aceptado). 10/12/2026: si quien
        # abre el enlace es personal de JANOTEC con sesión (p. ej. desde la copia del correo), no se acepta solo:
        # la respuesta le corresponde al cliente y se le pide confirmar a propósito
        "aceptar_ya": (request.method == "GET" and elegida == "aceptar" and not _es_personal(request.user)
                       and actividad.autorizacion != Actividad.Autorizacion.ACEPTADA),
        "es_personal": _es_personal(request.user),
    })


# --- Documentos del personal ---------------------------------------------------------
def _puede_ver_documentos(usuario, tecnico):
    return usuario.es_supervisor or usuario.pk == tecnico.pk


def _lleva_documentos(vista):
    """El personal JANOTEC y el de SST/SIG (11/12/2026: este solo para los suyos; lo revisa ``_puede_ver_documentos``)."""
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not (request.user.es_personal or request.user.es_sst):
            raise PermissionDenied
        return vista(request, *args, **kwargs)

    return envoltura


@login_required
@supervisor_requerido
def documentos(request):
    """Estado de los documentos de cada técnico y del personal SST/SIG (lo que se adjunta a las autorizaciones)."""
    tecnicos = Usuario.con_documentos().order_by("first_name", "username").prefetch_related(
        Prefetch("documentos", queryset=DocumentoPersonal.objects.filter(actual=True), to_attr="docs_actuales"))
    filas = []
    for t in tecnicos:
        actuales = {d.tipo: d for d in t.docs_actuales}
        filas.append({"tecnico": t, "docs": [(tipo, etiqueta, actuales.get(tipo)) for tipo, etiqueta in DocumentoPersonal.Tipo.choices]})
    return render(request, "cronograma/documentos.html", {"filas": filas, "tipos": DocumentoPersonal.Tipo.choices})


@login_required
@_lleva_documentos
def documentos_tecnico(request, pk=None):
    """Subir o actualizar los documentos de un técnico (el coordinador o el mismo técnico)."""
    tecnico = get_object_or_404(Usuario, pk=pk) if pk else request.user
    if not _puede_ver_documentos(request.user, tecnico):
        raise PermissionDenied
    if request.method == "POST":
        form = DocumentoForm(request.POST, request.FILES)
        if form.is_valid():
            doc = form.save(commit=False)
            doc.usuario = tecnico
            doc.subido_por = request.user
            doc.nombre_original = request.FILES["archivo"].name[:255]
            doc.save()
            messages.success(request, f"{doc.get_tipo_display()} actualizado para {tecnico}.")
            return redirect(request.path)
        for errores in form.errors.values():
            for e in errores:
                messages.error(request, e)
    actuales = DocumentoPersonal.actuales(tecnico)
    secciones = [(tipo, etiqueta, actuales.get(tipo), DocumentoForm(initial={"tipo": tipo}))
                 for tipo, etiqueta in DocumentoPersonal.Tipo.choices]
    historial = DocumentoPersonal.objects.filter(usuario=tecnico, actual=False)[:30]
    return render(request, "cronograma/documentos_tecnico.html",
                  {"tecnico": tecnico, "secciones": secciones, "historial": historial})


@login_required
@_lleva_documentos
def documento_descargar(request, pk):
    doc = get_object_or_404(DocumentoPersonal.objects.select_related("usuario"), pk=pk)
    if not _puede_ver_documentos(request.user, doc.usuario):
        raise Http404
    try:
        return FileResponse(doc.archivo.open("rb"), as_attachment=False, filename=doc.nombre_original)
    except FileNotFoundError:
        raise Http404("El archivo ya no está disponible.")


@login_required
def acompanamientos_sst(request):
    """Las visitas que llevan acompañamiento SST (HSE), de hoy en adelante: lo que SST/SIG tiene que cubrir.

    Solo consulta: la programación y la solicitud HSE las hace coordinación desde el cronograma (11/12/2026)."""
    if not request.user.ve_acompanamientos_sst:
        raise PermissionDenied
    hoy = timezone.localdate()
    actividades = (Actividad.objects.filter(Actividad.q_desde(hoy), sst=True)
                   .prefetch_related("encargados").order_by("fecha", "hora_inicio"))
    filas = [{"a": a, "cuando": servicios.cuando(a), "tecnicos": a.tecnicos(), "acompanante": a.acompanante_sst()}
             for a in actividades]
    if request.user.es_sst and request.GET.get("todas") != "1":
        # Primero lo suyo: las que lo piden a él o que aún no tienen persona HSE
        filas = [f for f in filas if f["acompanante"] == request.user or not f["a"].sst_persona.strip()]
    return render(request, "cronograma/acompanamientos_sst.html",
                  {"filas": filas, "todas": request.GET.get("todas") == "1"})


# --- Lo semanal: insumos, indicadores y correos -----------------------------------------
def _contexto_semana(request):
    lunes = _lunes(request)
    return {"lunes": lunes, "domingo": lunes + timedelta(days=6), "anterior": lunes - timedelta(days=7),
            "siguiente": lunes + timedelta(days=7)}


@login_required
@supervisor_requerido
def insumos(request):
    """Lo que hay que alistar en almacén: insumos sumados de toda la semana y por actividad."""
    ctx = _contexto_semana(request)
    actividades = list(semanal.actividades_de(ctx["lunes"]))
    consolidado = semanal.consolidar_insumos(actividades)
    from inventario.servicios import existencias_por_codigo
    existencias = existencias_por_codigo()
    for fila in consolidado:  # lo planeado con código del inventario se compara con lo que hay en bodega
        if fila["codigo"] and fila["codigo"] in existencias:
            fila["en_bodega"] = existencias[fila["codigo"]]
            fila["falta"] = max(fila["cantidad"] - fila["en_bodega"], 0)
    por_sede = {}
    for a in actividades:
        items = semanal.parse_insumos(a.insumos)
        if items:
            por_sede.setdefault(" · ".join(x for x in (a.cliente, a.sede) if x), []).extend(items)
    ctx.update(consolidado=consolidado, por_sede=sorted(por_sede.items()), pestana="insumos", resumen={
        "items": len(consolidado), "metros": round(sum(i["cantidad"] for i in consolidado if i["unidad"] == "m")),
        "unidades": round(sum(i["cantidad"] for i in consolidado if i["unidad"] == "und")), "sedes": len(por_sede)})
    return render(request, "cronograma/insumos.html", ctx)


@login_required
@supervisor_requerido
def indicadores(request):
    """Los indicadores de la semana ahora están en el Centro de indicadores (pestaña Cronograma, con esa semana)."""
    from urllib.parse import urlencode

    ctx = _contexto_semana(request)
    datos = {"pestana": "cronograma", "periodo": "rango", "desde": ctx["lunes"].isoformat(), "hasta": ctx["domingo"].isoformat()}
    return redirect(reverse("indicadores_centro") + "?" + urlencode(datos))


@login_required
@supervisor_requerido
def correos(request):
    """«Correos y envío»: destinatarios, vista previa, enviar todo, programar para el jueves y aviso de cambios."""
    ctx = _contexto_semana(request)
    lunes = ctx["lunes"]
    volver = f"{reverse('cronograma:correos')}?d={lunes:%Y-%m-%d}"
    if request.method == "POST":
        accion, faltan = request.POST.get("accion"), []
        if accion == "enviar":
            enviados, faltan = semanal.enviar_semana(lunes, request.user)
            messages.success(request, f"{semanal.semana_larga(lunes)}: enviados {enviados} correo(s).")
        elif accion == "cambios":
            enviados, faltan = semanal.notificar_cambios(lunes, request.user)
            messages.success(request, f"Aviso de cambios enviado: {enviados} correo(s).")
        elif accion == "uno":
            indice = request.POST.get("indice", "")
            correo = semanal.enviar_uno(lunes, int(indice), request.user) if indice.isdigit() else None
            if correo:
                messages.success(request, f"Enviado a {correo['nombre']} ({correo['email']}).")
            else:
                messages.error(request, "Ese destinatario no tiene correo: agréguelo en el Directorio.")
            return redirect(f"{volver}&ver={indice}")
        elif accion == "programar":
            ProgramacionSemana.objects.update_or_create(lunes=lunes, defaults={"programada_por": request.user})
            config = ConfiguracionEnvio.actual()
            aviso = "" if config.envio_automatico else " Ojo: el envío automático está apagado en Configuración del envío."
            messages.success(request, f"{semanal.semana_larga(lunes)} programada: se enviará sola el {config.get_hora_display()}.{aviso}")
        elif accion == "desprogramar":
            ProgramacionSemana.objects.filter(lunes=lunes).delete()
            messages.info(request, "Se quitó la programación del jueves para esta semana.")
        if faltan:
            messages.warning(request, "Sin correo: " + ", ".join(faltan) + ". Complételo en el Directorio o en Configuración → Usuarios.")
        return redirect(volver)
    cambio = semanal.cambios(lunes)
    lista, faltan = semanal.correos_semana(lunes, cambio=cambio if cambio and cambio["hay"] else None)
    for i, c in enumerate(lista):
        c["indice"] = i
    ver = request.GET.get("ver", "")
    if not ver.isdigit() and lista:
        ver = "0"
    actividades = list(semanal.actividades_de(lunes))
    grupos = [(titulo, [c for c in lista if c["tipo"] == tipo]) for tipo, titulo in (
        ("Técnico", "Técnicos"), ("Administrativa", "Administrativa (consolidado)"), ("SST", "Solicitudes SST"),
        ("Contacto", "Contactos / clientes"))]
    ctx.update(pestana="correos", cambio=cambio, correos=lista, faltan=faltan, ver=ver,
               grupos=[(t, cs) for t, cs in grupos if cs or t != "Contactos / clientes"],
               previa=lista[int(ver)] if ver.isdigit() and int(ver) < len(lista) else None,
               programada=ProgramacionSemana.objects.filter(lunes=lunes).first(), config=ConfiguracionEnvio.actual(),
               resumen={"actividades": len(actividades), "tecnicos": sum(1 for c in lista if c["tipo"] == "Técnico"),
                        "sst": sum(1 for a in actividades if a.sst), "faltan": len(faltan)})
    return render(request, "cronograma/correos.html", ctx)


# --- Lo que traía la plataforma anterior: vaciar, PDF, respaldo, historial, directorio… ---
@login_required
@supervisor_requerido
@require_POST
def vaciar(request):
    lunes = _lunes(request)
    actividades = list(semanal.actividades_de(lunes))
    for a in actividades:
        servicios.quitar(a, request.user)
    messages.info(request, f"Se vació el cronograma de la semana {semanal.etiqueta_semana(lunes)} ({len(actividades)} actividades).")
    return redirect(_url_semana(lunes))


@login_required
@personal_requerido
def pdf(request):
    nombre, contenido = herramientas.pdf_semana(_lunes(request))
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    modo = "attachment" if request.GET.get("descargar") else "inline"
    respuesta["Content-Disposition"] = f'{modo}; filename="{nombre}"'
    return respuesta


@login_required
@supervisor_requerido
def respaldo(request):
    lunes = _lunes(request)
    respuesta = JsonResponse(herramientas.respaldo(lunes), json_dumps_params={"ensure_ascii": False, "indent": 2})
    respuesta["Content-Disposition"] = f'attachment; filename="cronograma_janotec_{lunes:%Y-%m-%d}.json"'
    return respuesta


@login_required
@supervisor_requerido
@require_POST
def importar(request):
    form = ImportarForm(request.POST, request.FILES)
    if not form.is_valid():
        for errores in form.errors.values():
            for e in errores:
                messages.error(request, e)
        return redirect("cronograma:semana")
    r = herramientas.importar(form.cleaned_data["archivo"], request.user)
    partes = [f"{r['creadas']} actividad(es) importada(s)"]
    if r["repetidas"]:
        partes.append(f"{r['repetidas']} ya existían")
    if r["contactos"]:
        partes.append(f"{r['contactos']} contacto(s) nuevos en el directorio")
    messages.success(request, ". ".join(partes) + ".")
    if r["tecnicos_no_encontrados"]:
        messages.warning(request, "No se encontraron como usuarios: " + ", ".join(sorted(r["tecnicos_no_encontrados"]))
                         + ". Créelos en Configuración y asígnelos en cada actividad.")
    if r["sin_fecha"]:
        messages.warning(request, f"{r['sin_fecha']} fila(s) sin fecha no se importaron.")
    if r["vacias"]:
        messages.info(request, f"Se descartaron {r['vacias']} fila(s) vacías.")
    destino = min(r["semanas"]) if r["semanas"] else _lunes(request)
    return redirect(_url_semana(destino))


@login_required
@supervisor_requerido
def historial(request):
    """El «Historial (BD)» de la plataforma anterior: aquí todo queda guardado, sin Supabase."""
    rapido = request.GET.get("rapido", "")
    try:
        desde, hasta = date.fromisoformat(request.GET.get("desde", "")), date.fromisoformat(request.GET.get("hasta", ""))
    except ValueError:
        desde, hasta = herramientas.rango_rapido(rapido or "mes")
    if desde > hasta:
        desde, hasta = hasta, desde
    ctx = _contexto_semana(request)
    ctx.update(pestana="historial", desde=desde, hasta=hasta, ind=herramientas.historial(desde, hasta))
    return render(request, "cronograma/historial.html", ctx)


@login_required
@supervisor_requerido
def directorio(request):
    """Administrativa, SST y contactos; los técnicos son los usuarios de la plataforma (con su correo)."""
    if request.method == "POST":
        if request.POST.get("eliminar"):
            Contacto.objects.filter(pk=request.POST["eliminar"]).delete()
            messages.info(request, "Contacto eliminado.")
            return redirect("cronograma:directorio")
        contacto = get_object_or_404(Contacto, pk=request.POST["pk"]) if request.POST.get("pk") else None
        form = ContactoForm(request.POST, instance=contacto)
        if form.is_valid():
            form.save()
            messages.success(request, f"Directorio actualizado: {form.instance.nombre}.")
            return redirect("cronograma:directorio")
        for errores in form.errors.values():
            for e in errores:
                messages.error(request, e)
    ctx = _contexto_semana(request)
    ctx.update(pestana="directorio", contactos=Contacto.objects.all(), tecnicos=tecnicos_queryset(), form=ContactoForm(),
               tipos=[(v, e.split(" (")[0]) for v, e in Contacto.Tipo.choices])
    return render(request, "cronograma/directorio.html", ctx)


@login_required
@supervisor_requerido
def configuracion(request):
    config = ConfiguracionEnvio.actual()
    form = ConfiguracionEnvioForm(request.POST or None, instance=config)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Configuración del envío guardada.")
        return redirect("cronograma:configuracion")
    ctx = _contexto_semana(request)
    ctx.update(pestana="configuracion", form=form, config=config)
    return render(request, "cronograma/configuracion.html", ctx)


def _pdf_temporal(token=None, contenido=None):
    """Guarda (o abre) el PDF subido entre la vista previa y la confirmación."""
    import re
    import uuid
    from pathlib import Path

    carpeta = Path(settings.MEDIA_ROOT) / "tmp_no_programada"
    if contenido is not None:
        carpeta.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        (carpeta / f"{token}.pdf").write_bytes(contenido)
        return token
    if not token or not re.fullmatch(r"[0-9a-f]{32}", token):
        return None
    ruta = carpeta / f"{token}.pdf"
    return ruta if ruta.exists() else None


@login_required
@supervisor_requerido
def no_programada(request):
    """Registrar una visita no programada desde su acta de SafetyTrack: ticket, actividad y acta de una vez."""
    from io import BytesIO

    from accounts.models import Empresa, Sede
    from tickets.acta_safetytrack import ActaIlegible
    from tickets.models import Categoria

    from . import no_programada as np
    from .forms import tecnicos_queryset

    ctx = _contexto_semana(request)
    ctx.update(pestana="cronograma")
    if request.method == "POST" and request.FILES.get("pdf"):
        archivo = request.FILES["pdf"]
        contenido = archivo.read()
        try:
            p = np.propuesta(BytesIO(contenido))
        except ActaIlegible as e:
            messages.error(request, str(e))
            return redirect("cronograma:no_programada")
        if p["existente"] and p["existente"].ticket_id:
            messages.warning(request, f"El acta N.º {p['datos']['numero']} ya está en {p['existente'].ticket.radicado}.")
            return redirect(p["existente"].ticket.get_absolute_url())
        ctx.update(p=p, token=_pdf_temporal(contenido=contenido), nombre_pdf=archivo.name,
                   empresas=Empresa.objects.filter(activa=True).order_by("razon_social").prefetch_related("sedes"),
                   categorias=Categoria.objects.filter(activa=True).order_by("orden", "nombre"),
                   tecnicos=tecnicos_queryset(), tipos_ticket=Ticket.Tipo.choices,
                   tipos_actividad=[t for t in Actividad.Tipo.choices if t[0] != Actividad.Tipo.INTERNA])
        return render(request, "cronograma/no_programada.html", ctx)
    if request.method == "POST":
        ruta = _pdf_temporal(request.POST.get("token"))
        if ruta is None:
            messages.error(request, "Se perdió el PDF: súbalo de nuevo.")
            return redirect("cronograma:no_programada")
        try:
            sede = Sede.objects.select_related("empresa").get(pk=request.POST.get("sede"))
            categoria = Categoria.objects.get(pk=request.POST.get("categoria"))
            fecha = date.fromisoformat(request.POST.get("fecha", ""))
            from datetime import time as _t

            inicio = _t.fromisoformat(request.POST.get("hora_inicio", ""))
            fin = _t.fromisoformat(request.POST.get("hora_fin", ""))
        except (Sede.DoesNotExist, Categoria.DoesNotExist, ValueError):
            messages.error(request, "Revise cliente y sede, sistema, fecha y horas: falta alguno o no es válido.")
            return redirect("cronograma:no_programada")
        if fin <= inicio:
            messages.error(request, "La hora de fin debe ser después del inicio.")
            return redirect("cronograma:no_programada")
        ticket = None
        if request.POST.get("ticket"):
            ticket = Ticket.objects.filter(pk=request.POST["ticket"], empresa=sede.empresa).first()
            if ticket is None:
                messages.error(request, "El ticket elegido no es de ese cliente.")
                return redirect("cronograma:no_programada")
        encargados = list(tecnicos_queryset().filter(pk__in=request.POST.getlist("encargados")))
        with open(ruta, "rb") as f:
            datos_pdf = BytesIO(f.read())
        datos_pdf.name = "acta.pdf"
        try:
            t, actividad, acta, avisos = np.registrar(
                datos_pdf, empresa=sede.empresa, sede=sede, categoria=categoria,
                tipo_ticket=request.POST.get("tipo_ticket") or Ticket.Tipo.SOPORTE,
                tipo_actividad=request.POST.get("tipo_actividad") or Actividad.Tipo.SOPORTE,
                asunto=(request.POST.get("asunto") or "Visita no programada").strip(), fecha=fecha, inicio=inicio, fin=fin,
                encargados=encargados, usuario=request.user, ticket=ticket)
        except (ActaIlegible, ValueError) as e:
            messages.error(request, str(e))
            return redirect("cronograma:no_programada")
        ruta.unlink(missing_ok=True)
        messages.success(request, f"Listo: {t.radicado} con la visita del {fecha:%d/%m/%Y} en el cronograma y el acta "
                                  f"N.º {acta.numero}. Ya puede generar el informe.")
        for aviso in avisos:
            messages.warning(request, aviso)
        return redirect(t.get_absolute_url())
    return render(request, "cronograma/no_programada.html", ctx)


@login_required
@supervisor_requerido
def pico_placa(request):
    """Reglas de pico y placa, propuestas de la IA por aprobar, calendario de los vehículos y actividades en conflicto."""
    from . import picoplaca
    from .models import PicoPlaca, RevisionPicoPlaca

    if request.method == "POST":
        regla = get_object_or_404(PicoPlaca, pk=request.POST.get("regla"))
        accion = request.POST.get("accion")
        if accion == "aprobar":
            regla.aprobada, regla.revisada_por = True, request.user
            regla.save(update_fields=["aprobada", "revisada_por"])
            messages.success(request, f"Regla aprobada: {regla}. Desde ya bloquea el cronograma.")
        elif accion in ("descartar", "desactivar"):
            if regla.propuesta_ia and not regla.aprobada:
                regla.delete()
                messages.info(request, "Propuesta descartada.")
            else:
                regla.aprobada, regla.revisada_por = False, request.user
                regla.save(update_fields=["aprobada", "revisada_por"])
                messages.info(request, f"Regla desactivada: {regla}.")
        elif accion == "consultar_ia":
            try:
                resultados = picoplaca.revisar_con_ia([regla.ciudad])
            except Exception as e:  # noqa: BLE001
                messages.error(request, f"No se pudo consultar: {e}")
            else:
                for ciudad, texto, _ in resultados:
                    messages.info(request, f"{ciudad}: {texto}.")
        return redirect("cronograma:pico_placa")
    hoy = timezone.localdate()
    ctx = _contexto_semana(request)
    ctx.update(
        pestana="pico_placa", base=picoplaca.ciudad_base(), hoy=hoy,
        propuestas=PicoPlaca.objects.filter(aprobada=False, propuesta_ia=True),
        reglas=PicoPlaca.objects.exclude(aprobada=False, propuesta_ia=True),
        calendario=picoplaca.calendario(14, hoy), conflictos=picoplaca.actividades_en_conflicto(hoy),
        falta_base=picoplaca.falta_regla_base(hoy), ia_activa=bool(picoplaca.clave()),
        revisiones=RevisionPicoPlaca.objects.all(), por_revisar=picoplaca.ciudades_a_revisar(hoy, maximo=50),
    )
    return render(request, "cronograma/pico_placa.html", ctx)


@login_required
@supervisor_requerido
@require_POST
def pico_placa_ia(request):
    """Botón «Buscar decretos con IA»: revisa ahora todas las ciudades."""
    from . import picoplaca

    if not picoplaca.clave():
        messages.error(request, "La IA no está activada: falta PICOPLACA_API_KEY en el .env del servidor.")
        return redirect("cronograma:pico_placa")
    for ciudad, texto, _ in picoplaca.revisar_con_ia(picoplaca.ciudades_a_revisar()):
        messages.info(request, f"{ciudad}: {texto}.")
    return redirect("cronograma:pico_placa")


def visor(request, token):
    """Solo lectura, sin iniciar sesión (el «visor.html» de la plataforma anterior), para la administrativa."""
    lunes = herramientas.lunes_de_token(token)
    if lunes is None:
        return render(request, "cronograma/visor.html", {"invalido": True}, status=404)
    actividades = list(semanal.actividades_de(lunes))
    return render(request, "cronograma/visor.html", {
        "lunes": lunes, "domingo": lunes + timedelta(days=6),
        "actividades": semanal.por_dias(semanal.actividades_visibles(lunes), lunes, lunes + timedelta(days=6)),
        "insumos": semanal.consolidar_insumos(actividades), "semana": semanal.etiqueta_semana(lunes)})


@login_required
@supervisor_requerido
def compartir(request):
    """El enlace de solo lectura para quienes no usan la plataforma: se crea con un clic y se revoca si se filtra."""
    enlace = EnlaceCronograma.objects.filter(activo=True).first()
    if request.method == "POST":
        if request.POST.get("accion") == "revocar":
            EnlaceCronograma.objects.filter(activo=True).update(activo=False)
            messages.success(request, "Enlace revocado: ya no abre.")
        elif enlace is None:
            EnlaceCronograma.objects.create(creado_por=request.user)
            messages.success(request, "Enlace creado. Ya lo puede copiar y compartir.")
        return redirect("cronograma:compartir")
    if enlace:
        enlace.url = settings.SITIO_URL.rstrip("/") + reverse("cronograma:compartido", args=[enlace.token])
    ctx = _contexto_semana(request)
    ctx.update(pestana="compartir", enlace=enlace)
    return render(request, "cronograma/compartir.html", ctx)


@never_cache
def compartido(request, token):
    """El cronograma en vivo, sin iniciar sesión: abre en la semana actual y se puede pasar a otras."""
    enlace = EnlaceCronograma.objects.filter(token=token, activo=True).first()
    if enlace is None:
        return render(request, "cronograma/visor.html", {"invalido": True}, status=404)
    enlace.registrar_acceso()
    lunes = _lunes(request)
    actividades = list(semanal.actividades_de(lunes).select_related("ticket__empresa"))
    visibles = semanal.actividades_visibles(lunes).select_related("ticket__empresa")
    contexto = {"lunes": lunes, "domingo": lunes + timedelta(days=6),
                "actividades": semanal.por_dias(visibles, lunes, lunes + timedelta(days=6)),
                "insumos": semanal.consolidar_insumos(actividades), "semana": semanal.etiqueta_semana(lunes),
                "compartido": True, "anterior": lunes - timedelta(days=7), "siguiente": lunes + timedelta(days=7),
                "actualizado": timezone.localtime()}
    plantilla = "cronograma/_visor_contenido.html" if request.GET.get("parcial") else "cronograma/visor.html"
    return render(request, plantilla, contexto)


@login_required
@supervisor_requerido
@require_POST
def enviar_actividad(request, pk):
    """El correo de una sola actividad: a sus técnicos y a la administrativa."""
    actividad = get_object_or_404(Actividad.objects.prefetch_related("encargados"), pk=pk)
    enviados, faltan = semanal.enviar_actividad(actividad)
    messages.success(request, f"Correo de la actividad enviado ({enviados}).")
    if faltan:
        messages.warning(request, "Sin correo: " + ", ".join(faltan) + ".")
    return _volver(actividad)


@login_required
@supervisor_requerido
def correo_sst(request, pk):
    """Ver (y enviar ya, sin esperar la aceptación del cliente) la solicitud de acompañamiento HSE."""
    actividad = get_object_or_404(Actividad.objects.prefetch_related("encargados"), pk=pk)
    destino = servicios.correo_sst()
    if request.method == "POST":
        if not destino:
            messages.error(request, "Agregue el correo del área SST en el Directorio.")
        else:
            servicios.avisar_sst(actividad)
            messages.success(request, f"Solicitud HSE enviada a {destino}.")
        return _volver(actividad)
    return render(request, "cronograma/correo_sst.html", {"a": actividad, "texto": servicios.texto_sst(actividad),
                                                          "destino": destino, "lunes": Actividad.lunes_de(actividad.fecha)})


def horas_extras_requerido(vista):
    """Horas extras: el personal técnico (cada uno lo suyo) y quien las lleva (p. ej. Tatiana), aunque no sea técnico."""
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not (request.user.es_personal or request.user.lleva_horas_extras):
            raise PermissionDenied
        return vista(request, *args, **kwargs)

    return envoltura


@login_required
@horas_extras_requerido
def horas_extras(request):
    """Auto reporte de salida a campo, con la validación de cada momento (ver ``cronograma/horas_validacion.py``).

    Acciones (POST «accion»): iniciar / iniciar_tardio, cerrar / cerrar_tardio (con «reporte»), validar (encargada:
    aprobar o rechazar con nota). Cada momento lleva foto y la ubicación del celular, esté donde esté.
    El técnico ve lo suyo; quien gestiona las horas ve todo, valida y descarga el Excel."""
    from . import horas_validacion as hv
    from .forms import CierreHorasExtraForm, ReporteHorasExtraForm
    from .models import ReporteHorasExtra

    V = ReporteHorasExtra.Validacion
    accion = request.POST.get("accion", "") if request.method == "POST" else ""
    ahora = timezone.localtime()

    # --- Inicio: en el momento (hora del servidor + ubicación + foto) o tardío (hora escrita + motivo) ---
    tardio = accion == "iniciar_tardio"
    es_inicio = accion in ("iniciar", "iniciar_tardio")
    if es_inicio and not tardio:
        form = ReporteHorasExtraForm(request.POST, request.FILES, usuario=request.user, prefix="i")
    else:
        form = ReporteHorasExtraForm(usuario=request.user, prefix="i")
    if tardio:
        form_tardio = ReporteHorasExtraForm(request.POST, request.FILES, usuario=request.user, tardio=True, prefix="t")
    else:
        form_tardio = ReporteHorasExtraForm(usuario=request.user, tardio=True, prefix="t")
    if es_inicio:
        activo = form_tardio if tardio else form
        if activo.is_valid():
            reporte = activo.save(commit=False)
            if not request.user.gestiona_horas_extras:
                reporte.colaborador = request.user
            reporte.registrado_por = request.user
            if tardio:
                reporte.salida_tardia = True
                reporte.motivo_salida = activo.cleaned_data["motivo"].strip()
            else:
                reporte.fecha, reporte.hora_salida = ahora.date(), ahora.time().replace(second=0, microsecond=0)
                hv.registrar_ubicacion(reporte, "salida", hv.leer_ubicacion(request.POST))
            hv.actualizar_estado(reporte)
            reporte.save()
            aviso = ""
            if not tardio and reporte.lat_salida is None:
                aviso = " Ojo: no llegó la ubicación del celular; quedará por validar."
            messages.success(request, f"Inicio registrado el {reporte.fecha:%d/%m/%Y} a las {reporte.hora_salida:%H:%M} en "
                                      f"{reporte.cliente}. Al terminar, registre el fin con su foto.{aviso}")
            return redirect("cronograma:horas_extras")

    # --- Fin ---
    if accion in ("cerrar", "cerrar_tardio"):
        reporte = get_object_or_404(ReporteHorasExtra, pk=request.POST.get("reporte"), hora_llegada__isnull=True)
        if reporte.colaborador_id != request.user.pk and not request.user.gestiona_horas_extras:
            raise Http404
        tarde = accion == "cerrar_tardio"
        prefijo = f"{'t' if tarde else 'c'}{reporte.pk}"
        cierre = CierreHorasExtraForm(request.POST, request.FILES, instance=reporte, prefix=prefijo, tardio=tarde)
        if cierre.is_valid():
            reporte = cierre.save(commit=False)
            reporte.cerrado_en, reporte.cerrado_por = timezone.now(), request.user
            if tarde:
                reporte.llegada_tardia = True
                reporte.motivo_llegada = cierre.cleaned_data["motivo"].strip()
            else:
                reporte.hora_llegada = ahora.time().replace(second=0, microsecond=0)
                hv.registrar_ubicacion(reporte, "llegada", hv.leer_ubicacion(request.POST))
            hv.actualizar_estado(reporte)
            reporte.save()
            estado = "Quedó verificado." if reporte.validacion == V.VERIFICADO else "Queda por validar."
            messages.success(request, f"Fin registrado a las {reporte.hora_llegada:%H:%M}: {reporte.duracion} h en "
                                      f"{reporte.cliente}. {estado}")
        else:
            errores = "; ".join(e for lista in cierre.errors.values() for e in lista)
            messages.error(request, f"No se registró el fin: {errores}")
        return redirect("cronograma:horas_extras")

    # --- Validar ---
    if accion == "validar":
        if not request.user.gestiona_horas_extras:
            raise PermissionDenied
        reporte = get_object_or_404(ReporteHorasExtra, pk=request.POST.get("reporte"))
        decision, nota = request.POST.get("decision"), (request.POST.get("nota") or "").strip()[:300]
        if decision == "rechazar" and len(nota) < 5:
            messages.error(request, "Para rechazar las horas escriba el motivo.")
        elif decision in ("aprobar", "rechazar"):
            reporte.validacion = V.APROBADO if decision == "aprobar" else V.RECHAZADO
            reporte.validado_por, reporte.validado_en, reporte.nota_validacion = request.user, timezone.now(), nota
            reporte.save(update_fields=["validacion", "validado_por", "validado_en", "nota_validacion"])
            messages.success(request, f"Horas de {reporte.colaborador} del {reporte.fecha:%d/%m/%Y}: "
                                      f"{reporte.get_validacion_display().lower()}.")
        return redirect(reverse("cronograma:horas_extras") + f"?mes={reporte.fecha:%Y-%m}")
    abiertos = ReporteHorasExtra.objects.filter(hora_llegada__isnull=True).select_related("colaborador")
    if not request.user.gestiona_horas_extras:
        abiertos = abiertos.filter(colaborador=request.user)
    abiertos = [(r, CierreHorasExtraForm(instance=r, prefix=f"c{r.pk}"),
                 CierreHorasExtraForm(instance=r, prefix=f"t{r.pk}", tardio=True)) for r in abiertos]

    hoy = timezone.localdate()
    try:
        anio, mes = (int(x) for x in request.GET.get("mes", f"{hoy:%Y-%m}").split("-"))
        date(anio, mes, 1)
    except ValueError:
        anio, mes = hoy.year, hoy.month
    reportes = (ReporteHorasExtra.objects.filter(fecha__year=anio, fecha__month=mes)
                .select_related("colaborador", "registrado_por", "cerrado_por", "validado_por"))
    if not request.user.gestiona_horas_extras:
        reportes = reportes.filter(colaborador=request.user)
    reportes = list(reportes)
    for r in reportes:
        r.alertas = hv.alertas(r)
        r.mapa_salida, r.mapa_llegada = hv.mapa(r.lat_salida, r.lon_salida), hv.mapa(r.lat_llegada, r.lon_llegada)
    minutos_por_colaborador = {}
    for r in reportes:
        minutos_por_colaborador[r.colaborador] = minutos_por_colaborador.get(r.colaborador, 0) + r.minutos
    resumen = sorted(minutos_por_colaborador.items(), key=lambda x: (x[0].get_full_name() or x[0].username).casefold())
    total_mes = sum(minutos_por_colaborador.values())
    totales = [(c, f"{m // 60}:{m % 60:02d}") for c, m in resumen]

    if request.user.gestiona_horas_extras and request.GET.get("formato") == "excel":
        return _excel_horas_extras(reportes, anio, mes, resumen)

    colaborador = request.GET.get("colaborador", "") if request.user.gestiona_horas_extras else ""
    if colaborador:
        reportes = [r for r in reportes if str(r.colaborador_id) == colaborador]
    por_validar = [r for r in reportes if r.validacion == V.POR_VALIDAR and not r.abierto]

    return render(request, "cronograma/horas_extras.html", {
        "form": form, "form_tardio": form_tardio, "abrir_tardio": tardio, "reportes": reportes, "totales": totales,
        "colaborador": colaborador, "total_mes": f"{total_mes // 60}:{total_mes % 60:02d}",
        "mes": f"{anio}-{mes:02d}", "abiertos": abiertos, "por_validar": por_validar,
    })


def _excel_horas_extras(reportes, anio, mes, resumen):
    """El Excel del mes con cómo se registró cada momento, el enlace a la ubicación en el mapa y la validación."""
    from openpyxl import Workbook

    def nombre(u):
        return (u.get_full_name() or u.username) if u else ""

    def como(r, momento):
        if momento == "llegada" and r.abierto:
            return ""
        if getattr(r, f"{momento}_tardia"):
            return "Tardío: " + getattr(r, f"motivo_{momento}")
        return "En el momento"

    libro = Workbook()
    hoja = libro.active
    hoja.title = "Horas extras"
    hoja.append(["Colaborador", "Fecha", "Fue", "Hora de inicio", "Inicio", "Ubicación del inicio",
                 "Hora de fin", "Fin", "Ubicación del fin", "Horas", "Cliente",
                 "Validación", "Alertas", "Validó", "Nota de la validación", "Registró"])
    for r in sorted(reportes, key=lambda x: (x.fecha, x.hora_salida)):
        hoja.append([nombre(r.colaborador), r.fecha, r.rol_corto, r.hora_salida.strftime("%H:%M"), como(r, "salida"),
                     r.mapa_salida, r.hora_llegada.strftime("%H:%M") if r.hora_llegada else "Sin terminar",
                     como(r, "llegada"), r.mapa_llegada, round(r.minutos / 60, 2), r.cliente,
                     r.get_validacion_display(), "; ".join(r.alertas), nombre(r.validado_por), r.nota_validacion,
                     nombre(r.registrado_por)])
        hoja.cell(hoja.max_row, 2).number_format = "DD/MM/YYYY"
        for columna in (6, 9):  # la ubicación como enlace «Ver en el mapa»
            celda = hoja.cell(hoja.max_row, columna)
            if celda.value:
                celda.hyperlink, celda.value, celda.style = celda.value, "Ver en el mapa", "Hyperlink"
    for n, ancho in enumerate((30, 12, 13, 10, 30, 30, 10, 30, 30, 8, 34, 26, 50, 26, 30, 26)):
        hoja.column_dimensions[chr(65 + n)].width = ancho
    hoja.freeze_panes = "A2"
    consolidado = libro.create_sheet("Consolidado mensual")
    consolidado.append(["Colaborador", "Horas registradas (sin las rechazadas)"])
    for colaborador, minutos in resumen:
        consolidado.append([nombre(colaborador), timedelta(minutes=minutos)])
    consolidado.append(["Total del mes", timedelta(minutes=sum(minutos for _, minutos in resumen))])
    for celdas in consolidado.iter_rows(min_row=2, min_col=2, max_col=2):
        celdas[0].number_format = "[h]:mm"
    consolidado.column_dimensions["A"].width = 35
    consolidado.column_dimensions["B"].width = 42
    consolidado.freeze_panes = "A2"
    respuesta = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    respuesta["Content-Disposition"] = f'attachment; filename="horas_extras_{anio}-{mes:02d}.xlsx"'
    libro.save(respuesta)
    return respuesta


@login_required
@horas_extras_requerido
def horas_extras_corregir(request, pk):
    """Quien lleva las horas extras corrige o borra un registro que quedó mal (18/11/2026).

    Siempre con el motivo: al corregir, el registro queda «Aprobado» con la nota «Corregido: …»
    (quién y cuándo quedan en validado_por / validado_en); al borrar, desaparece y deja de sumar."""
    from .forms import CorregirHorasExtraForm
    from .models import ReporteHorasExtra

    if not request.user.gestiona_horas_extras:
        raise PermissionDenied
    reporte = get_object_or_404(ReporteHorasExtra.objects.select_related("colaborador"), pk=pk)
    volver = reverse("cronograma:horas_extras") + f"?mes={reporte.fecha:%Y-%m}"
    form = CorregirHorasExtraForm(request.POST or None, instance=reporte)
    if request.method == "POST" and request.POST.get("accion") == "borrar":
        motivo = (request.POST.get("motivo") or "").strip()
        if len(motivo) < 5:
            messages.error(request, "Para borrar el registro escriba el motivo.")
        else:
            descripcion = f"{reporte.colaborador} del {reporte.fecha:%d/%m/%Y} ({reporte.cliente})"
            reporte.delete()
            messages.success(request, f"Se borró el registro de horas extras de {descripcion}. Motivo: {motivo}")
            return redirect(volver)
    elif request.method == "POST" and form.is_valid():
        reporte = form.save(commit=False)
        if reporte.hora_llegada and not reporte.cerrado_en:
            reporte.cerrado_en, reporte.cerrado_por = timezone.now(), request.user
        reporte.validacion = ReporteHorasExtra.Validacion.APROBADO
        reporte.validado_por, reporte.validado_en = request.user, timezone.now()
        reporte.nota_validacion = f"Corregido: {form.cleaned_data['motivo'].strip()}"[:300]
        reporte.save()
        messages.success(request, f"Registro corregido: {reporte.colaborador} del {reporte.fecha:%d/%m/%Y}, "
                                  f"{reporte.duracion} h.")
        return redirect(volver)
    return render(request, "cronograma/horas_extras_corregir.html", {"r": reporte, "form": form, "volver": volver})


@login_required
@horas_extras_requerido
def horas_extras_foto(request, pk, cual):
    """La foto de inicio o de fin de un reporte de horas extras: la ve quien lo hizo y la coordinación."""
    from .models import ReporteHorasExtra

    reporte = get_object_or_404(ReporteHorasExtra, pk=pk)
    if reporte.colaborador_id != request.user.pk and not request.user.gestiona_horas_extras:
        raise Http404
    archivo = {"salida": reporte.evidencia_salida, "llegada": reporte.evidencia_llegada}.get(cual)
    if not archivo:
        raise Http404
    try:
        return FileResponse(archivo.open("rb"), as_attachment=False)
    except FileNotFoundError:
        raise Http404("La foto ya no está disponible.")


@login_required
@supervisor_requerido
def respuesta_cliente(request, pk):
    """Registrar la respuesta que el cliente dio por fuera del botón (14/12/2026): p. ej. Fernando Currea aprobó
    respondiendo el correo. Queda como si hubiera oprimido el botón (estado del ticket, aviso a coordinación y, si
    aún no había salido, la solicitud SST), con constancia de quién la registró y cómo respondió el cliente."""
    actividad = get_object_or_404(Actividad, pk=pk)
    if request.method == "POST":
        aceptada = request.POST.get("respuesta") == "aceptada"
        medio = request.POST.get("medio", "correo")[:40]
        nombre = request.POST.get("nombre", "").strip()[:120]
        motivo = request.POST.get("motivo", "").strip()[:300]
        servicios.responder_autorizacion(actividad, aceptada, motivo=motivo, correo=request.POST.get("correo", ""),
                                         nombre=f"{nombre or 'el cliente'} (por {medio}; registró "
                                                f"{request.user.get_full_name() or request.user.username})")
        if aceptada and actividad.sst and not Actividad.objects.get(pk=pk).sst_enviada:
            servicios.avisar_sst(actividad)
        messages.success(request, f"Quedó registrado: el cliente {'aceptó' if aceptada else 'rechazó'} la visita del "
                                  f"{actividad.fecha:%d/%m} ({actividad.cliente}).")
        return _volver(actividad)
    return render(request, "cronograma/respuesta_cliente.html", {"a": actividad, "lunes": Actividad.lunes_de(actividad.fecha)})
