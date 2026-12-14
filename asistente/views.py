"""Pantallas del asistente: preguntar, alertas, informes de mejora y lo aprendido. Solo coordinación y Dirección."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import informe as informes
from . import respuestas, senales
from .forms import NotaForm, PreguntaForm, SugerenciaForm, ValorarForm
from .models import Consulta, InformeMejora, NotaAprendida, Sugerencia
from .permisos import asistente_requerido

PESTANAS = ["preguntar", "alertas", "informes", "aprendido"]


def _a(pestana, **extra):
    consulta = "&".join(f"{k}={v}" for k, v in extra.items())
    return f"{reverse('asistente:inicio')}?pestana={pestana}{'&' + consulta if consulta else ''}"


@login_required
@asistente_requerido
def inicio(request):
    pestana = request.GET.get("pestana") if request.GET.get("pestana") in PESTANAS else "preguntar"
    contexto = {"pestana": pestana, "ia": respuestas.ia_disponible()}
    if pestana == "preguntar":
        contexto["form"] = PreguntaForm()
        contexto["consultas"] = Consulta.objects.filter(usuario=request.user)[:15]
        contexto["actual"] = Consulta.objects.filter(usuario=request.user, pk=request.GET.get("consulta") or 0).first()
    elif pestana == "alertas":
        contexto["alertas"] = senales.alertas()
    elif pestana == "informes":
        contexto["informes"] = InformeMejora.objects.prefetch_related("sugerencias")[:20]
    else:
        contexto["notas"] = NotaAprendida.objects.all()
    return render(request, "asistente/inicio.html", contexto)


@login_required
@asistente_requerido
@require_POST
def preguntar(request):
    form = PreguntaForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Escriba la pregunta (máximo 1.000 caracteres).")
        return redirect(_a("preguntar"))
    consulta = respuestas.responder(request.user, form.cleaned_data["pregunta"].strip())
    return redirect(_a("preguntar", consulta=consulta.pk))


@login_required
@asistente_requerido
@require_POST
def valorar(request, pk):
    consulta = get_object_or_404(Consulta, pk=pk, usuario=request.user)
    form = ValorarForm(request.POST, instance=consulta)
    if form.is_valid():
        form.save()
        messages.success(request, "Gracias. Con esto el asistente mejora sus próximas respuestas e informes.")
    return redirect(_a("preguntar", consulta=pk))


@login_required
@asistente_requerido
def informe(request, pk):
    obj = get_object_or_404(InformeMejora.objects.prefetch_related("sugerencias"), pk=pk)
    return render(request, "asistente/informe.html", {"informe": obj, "estados": Sugerencia.Estado.choices,
                                                      "actual": obj.senales.get("actual", {}),
                                                      "anterior": obj.senales.get("anterior", {})})


@login_required
@asistente_requerido
@require_POST
def generar_informe(request):
    """Arma el informe de los últimos 7 días ahora mismo, sin enviarlo por correo."""
    obj = informes.generar(enviar=False)
    messages.success(request, "Informe listo. No se envió por correo: el envío automático es el del lunes.")
    return redirect("asistente:informe", pk=obj.pk)


@login_required
@asistente_requerido
@require_POST
def sugerencia(request, pk):
    obj = get_object_or_404(Sugerencia, pk=pk)
    form = SugerenciaForm(request.POST, instance=obj)
    if form.is_valid():
        form.save()
        messages.success(request, f"Sugerencia marcada como «{obj.get_estado_display().lower()}».")
    return redirect("asistente:informe", pk=obj.informe_id)


@login_required
@asistente_requerido
def nota(request, pk=None):
    obj = get_object_or_404(NotaAprendida, pk=pk) if pk else None
    form = NotaForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        nueva = form.save(commit=False)
        if not nueva.creada_por_id:
            nueva.creada_por = request.user
        nueva.save()
        messages.success(request, "Guardado. El asistente lo tendrá en cuenta desde ya.")
        return redirect(_a("aprendido"))
    return render(request, "asistente/nota.html", {"form": form, "nota": obj})


@login_required
@asistente_requerido
@require_POST
def nota_borrar(request, pk):
    get_object_or_404(NotaAprendida, pk=pk).delete()
    messages.success(request, "Nota eliminada.")
    return redirect(_a("aprendido"))
