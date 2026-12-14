"""Pantallas del módulo SECOP: procesos, ficha con revisión, perfil de la empresa y «Lo que nos falta»."""
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import datos_abiertos, pliego, prefiltro, revision
from .forms import (AgregarProcesoForm, BrechaForm, CertificacionForm, CodigoForm, DocumentoForm, ExperienciaForm,
                    PerfilForm, PersonalForm, SeguimientoForm)
from .models import (Brecha, Certificacion, CodigoUNSPSC, DocumentoProceso, EjecucionAutomatica, Evaluacion,
                     ExperienciaContrato, PerfilEmpresa, PersonalClave, Proceso, RequisitoEvaluado)
from .permisos import secop_requerido

ACTIVOS = [Proceso.Seguimiento.NUEVO, Proceso.Seguimiento.EN_REVISION, Proceso.Seguimiento.PREPARANDO]


@login_required
@secop_requerido
def procesos(request):
    """Los procesos traídos del SECOP II, ordenados por afinidad con el perfil, con el resultado de su revisión."""
    ultimo = Evaluacion.objects.filter(proceso=OuterRef("pk")).order_by("-creada").values("veredicto")[:1]
    qs = Proceso.objects.prefetch_related("evaluaciones").annotate(veredicto=Subquery(ultimo))
    activos = qs.filter(seguimiento__in=ACTIVOS).exclude(afinidad=0)
    vista = request.GET.get("ver", "activos")
    if vista == "activos":
        qs = activos
    elif vista in Evaluacion.Veredicto.values:
        qs = activos.filter(veredicto=vista)
    elif vista == "sin_revisar":
        qs = activos.filter(veredicto__isnull=True)
    elif vista in Proceso.Seguimiento.values:
        qs = qs.filter(seguimiento=vista)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(entidad__icontains=q) | Q(descripcion__icontains=q) | Q(nombre__icontains=q)
                       | Q(id_proceso__icontains=q) | Q(departamento__icontains=q))
    perfil = PerfilEmpresa.actual()
    conteo = Counter(activos.values_list("veredicto", flat=True))
    resumen = [{"ver": v, "nombre": nombre, "n": conteo.get(v, 0),
                "clase": {"cumple": "success", "parcial": "warning", "no_cumple": "danger"}.get(v, "secondary")}
               for v, nombre in Evaluacion.Veredicto.choices]
    resumen.append({"ver": "sin_revisar", "nombre": "Sin revisar", "n": conteo.get(None, 0), "clase": "light"})
    return render(request, "secop/procesos.html", {
        "procesos": qs[:200], "vista": vista, "q": q, "seguimientos": Proceso.Seguimiento.choices,
        "resumen": resumen, "ejecucion": EjecucionAutomatica.objects.first(),
        "agregar": AgregarProcesoForm(), "perfil_listo": perfil.codigos.exists() or bool(perfil.palabras_clave),
        "ia": revision.ia_disponible(),
    })


@login_required
@secop_requerido
@require_POST
def traer(request):
    """Trae del SECOP II los procesos abiertos de los últimos días que coinciden con el perfil."""
    try:
        dias = max(1, min(60, int(request.POST.get("dias", 15))))
    except ValueError:
        dias = 15
    try:
        nuevos, actualizados = datos_abiertos.traer(dias=dias)
    except datos_abiertos.DatosNoDisponibles as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Listo: {nuevos} procesos nuevos y {actualizados} actualizados de los últimos {dias} días.")
    return redirect("secop:procesos")


@login_required
@secop_requerido
@require_POST
def agregar(request):
    """Agrega un proceso por su ID, aunque no haya salido en la búsqueda."""
    form = AgregarProcesoForm(request.POST)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors["id_proceso"]))
        return redirect("secop:procesos")
    id_proceso = form.cleaned_data["id_proceso"]
    try:
        registro = datos_abiertos.buscar_por_id(id_proceso)
    except datos_abiertos.DatosNoDisponibles as e:
        messages.error(request, str(e))
        return redirect("secop:procesos")
    if not registro:
        messages.error(request, f"No encontré {id_proceso} en los datos abiertos del SECOP II. Si se publicó hoy, "
                                "puede tardar un día en aparecer.")
        return redirect("secop:procesos")
    datos_abiertos.guardar([registro])
    return redirect("secop:proceso", pk=Proceso.objects.get(id_proceso=id_proceso).pk)


@login_required
@secop_requerido
def proceso(request, pk):
    """Ficha del proceso: datos, documentos, revisión de requisitos y seguimiento."""
    p = get_object_or_404(Proceso, pk=pk)
    seguimiento = SeguimientoForm(instance=p)
    documento = DocumentoForm()
    if request.method == "POST":
        if "guardar_seguimiento" in request.POST:
            seguimiento = SeguimientoForm(request.POST, instance=p)
            if seguimiento.is_valid():
                seguimiento.save()
                messages.success(request, "Seguimiento guardado.")
                return redirect("secop:proceso", pk=p.pk)
        elif "subir" in request.POST:
            documento = DocumentoForm(request.POST, request.FILES)
            if documento.is_valid():
                d = documento.save(commit=False)
                d.proceso, d.subido_por = p, request.user
                d.texto, d.paginas = documento.texto, documento.paginas
                d.save()
                aviso = " Es escaneado: la revisión lo leerá como imagen." if \
                    pliego.es_escaneado(d.texto, d.paginas) else ""
                messages.success(request, f"Documento subido ({d.paginas} páginas).{aviso}")
                return redirect("secop:proceso", pk=p.pk)
    publicados, error_publicados = [], ""
    if request.GET.get("documentos"):
        try:
            publicados = datos_abiertos.documentos_publicados(p.id_portafolio)
        except datos_abiertos.DatosNoDisponibles as e:
            error_publicados = str(e)
    evaluacion = p.ultima_evaluacion
    return render(request, "secop/proceso.html", {
        "p": p, "seguimiento": seguimiento, "documento": documento, "evaluacion": evaluacion,
        "requisitos": evaluacion.requisitos.select_related("brecha") if evaluacion else [],
        "anteriores": p.evaluaciones.order_by("-creada")[1:6], "publicados": publicados,
        "buscados": bool(request.GET.get("documentos")), "error_publicados": error_publicados,
        "ia": revision.ia_disponible(), "quedan": max(0, revision.revisiones_por_dia() - revision.revisiones_hoy()),
    })


@login_required
@secop_requerido
@require_POST
def borrar_documento(request, pk):
    d = get_object_or_404(DocumentoProceso, pk=pk)
    proceso_pk = d.proceso_id
    d.archivo.delete(save=False)
    d.delete()
    messages.success(request, "Documento quitado.")
    return redirect("secop:proceso", pk=proceso_pk)


@login_required
@secop_requerido
@require_POST
def revisar(request, pk):
    """Pide a Claude la revisión de requisitos del proceso contra el perfil."""
    p = get_object_or_404(Proceso, pk=pk)
    try:
        evaluacion = revision.revisar(p, request.user)
    except revision.RevisionNoDisponible as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Revisión lista: {evaluacion.get_veredicto_display().lower()}.")
    return redirect("secop:proceso", pk=p.pk)


# --- Perfil de la empresa -----------------------------------------------------------
LISTAS = {
    "codigo": (CodigoUNSPSC, CodigoForm, "Código UNSPSC"),
    "experiencia": (ExperienciaContrato, ExperienciaForm, "Contrato de experiencia"),
    "certificacion": (Certificacion, CertificacionForm, "Certificación"),
    "personal": (PersonalClave, PersonalForm, "Persona"),
}


@login_required
@secop_requerido
def perfil(request):
    """Lo que la empresa tiene para presentarse: RUP, códigos, experiencia, certificaciones, personal e indicadores."""
    perfil_obj = PerfilEmpresa.actual()
    form = PerfilForm(instance=perfil_obj)
    if request.method == "POST":
        form = PerfilForm(request.POST, instance=perfil_obj)
        if form.is_valid():
            form.save()
            prefiltro.recalcular_todos(perfil_obj)
            messages.success(request, "Perfil guardado. La afinidad de los procesos se recalculó.")
            return redirect("secop:perfil")
    return render(request, "secop/perfil.html", {"perfil": perfil_obj, "form": form})


@login_required
@secop_requerido
def perfil_item(request, lista, pk=None):
    """Agrega o edita un elemento del perfil (código, contrato, certificación o persona)."""
    if lista not in LISTAS:
        return redirect("secop:perfil")
    modelo, Formulario, titulo = LISTAS[lista]
    perfil_obj = PerfilEmpresa.actual()
    item = get_object_or_404(modelo, pk=pk, perfil=perfil_obj) if pk else None
    form = Formulario(instance=item)
    if request.method == "POST":
        if pk and "borrar" in request.POST:
            if getattr(item, "soporte", None):
                item.soporte.delete(save=False)
            item.delete()
            messages.success(request, f"{titulo} quitado.")
            if lista == "codigo":
                prefiltro.recalcular_todos(perfil_obj)
            return redirect(f"{_url_perfil()}#{lista}")
        form = Formulario(request.POST, request.FILES, instance=item)
        if form.is_valid():
            nuevo = form.save(commit=False)
            nuevo.perfil = perfil_obj
            nuevo.save()
            if lista == "codigo":
                prefiltro.recalcular_todos(perfil_obj)
            messages.success(request, f"{titulo} guardado.")
            return redirect(f"{_url_perfil()}#{lista}")
    return render(request, "secop/perfil_item.html", {"form": form, "titulo": titulo, "item": item, "lista": lista})


def _url_perfil():
    from django.urls import reverse

    return reverse("secop:perfil")


# --- Lo que nos falta ---------------------------------------------------------------
@login_required
@secop_requerido
def brechas(request):
    """Lo que nos faltó en los procesos revisados, sumado: cuántas veces y por cuánto dinero."""
    ver = request.GET.get("ver", "pendientes")
    qs = Brecha.objects.annotate(veces=Count("requisitos__evaluacion__proceso", distinct=True))
    if ver == "pendientes":
        qs = qs.filter(estado__in=[Brecha.Estado.ABIERTA, Brecha.Estado.EN_CURSO])
    elif ver in Brecha.Estado.values:
        qs = qs.filter(estado=ver)
    lista = list(qs.order_by("-veces", "categoria", "nombre"))
    # Valor de los procesos donde faltó cada cosa (cada proceso una vez, aunque tenga varias revisiones)
    valores = {}
    for brecha_id, proceso_id, precio in (RequisitoEvaluado.objects.filter(brecha__in=lista)
                                          .values_list("brecha_id", "evaluacion__proceso_id",
                                                       "evaluacion__proceso__precio_base").distinct()):
        valores.setdefault(brecha_id, {})[proceso_id] = precio or 0
    for b in lista:
        b.en_juego = sum(valores.get(b.pk, {}).values())
    return render(request, "secop/brechas.html", {"brechas": lista, "ver": ver, "estados": Brecha.Estado.choices})


@login_required
@secop_requerido
def brecha(request, pk):
    """Una brecha: en qué procesos nos faltó, y su plan (responsable, fecha meta, estado)."""
    b = get_object_or_404(Brecha, pk=pk)
    form = BrechaForm(instance=b)
    if request.method == "POST":
        form = BrechaForm(request.POST, instance=b)
        if form.is_valid():
            form.save()
            messages.success(request, "Plan guardado.")
            return redirect("secop:brechas")
    requisitos = (RequisitoEvaluado.objects.filter(brecha=b).select_related("evaluacion__proceso")
                  .order_by("-evaluacion__creada"))
    return render(request, "secop/brecha.html", {"b": b, "form": form, "requisitos": requisitos})
