"""El informe de mejora: cifras de la semana, alertas de hoy y sugerencias; se guarda y se envía por correo.

El correo sale con la plantilla con diseño de la plataforma (tickets.notificaciones._enviar), como todos los avisos.
Destinatarios: los coordinadores activos, o los correos de ASISTENTE_INFORME_PARA (separados por comas) si existe.
"""
import os
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from accounts.models import Usuario

from . import respuestas, senales
from .models import InformeMejora, Sugerencia


def destinatarios():
    propios = [c.strip() for c in os.environ.get("ASISTENTE_INFORME_PARA", "").split(",") if c.strip()]
    if propios:
        return propios
    return [u.email for u in Usuario.coordinadores() if u.email]


def _sin_dos_puntos(texto):
    """La plantilla convierte «Etiqueta: valor» en tabla; en texto libre los dos puntos se cambian por una raya."""
    return " ".join(texto.split()).replace(": ", " — ")


def cuerpo_correo(informe):
    a = informe.senales.get("actual", {})
    lineas = [_sin_dos_puntos(informe.resumen), ""]
    lineas += [f"Tickets nuevos: {a.get('tickets_creados', 0)}", f"Tickets cerrados: {a.get('tickets_cerrados', 0)}",
               f"Aplazamientos: {a.get('aplazamientos', 0)}"]
    if a.get("calificacion_promedio") is not None:
        lineas.append(f"Calificación promedio: {a['calificacion_promedio']} / 10")
    lineas.append("")
    for n, s in enumerate(informe.sugerencias.all(), 1):
        lineas += [f"{n}. {_sin_dos_puntos(s.titulo)}", _sin_dos_puntos(s.detalle), ""]
    alertas = informe.senales.get("alertas", [])
    if alertas:
        lineas.append("Hoy hay alertas abiertas en el asistente — " + "; ".join(
            f"{_sin_dos_puntos(x['titulo']).lower()} ({x['total']})" for x in alertas[:5]) + ".")
        lineas.append("")
    lineas += [f"{settings.SITIO_URL.rstrip('/')}{reverse('asistente:informe', args=[informe.pk])}", "",
               "— Asistente del Coordinador TIC · JANOTEC"]
    return "\n".join(lineas)


def generar(desde=None, hasta=None, enviar=True):
    """Arma y guarda el informe de los 7 días que terminan ayer (o del periodo dado) y lo envía si ``enviar``."""
    hasta = hasta or timezone.localdate() - timedelta(days=1)
    desde = desde or hasta - timedelta(days=6)
    datos = senales.resumen_periodo(desde, hasta)
    resumen, sugerencias, con_ia = respuestas.redactar_informe(datos)
    with transaction.atomic():
        informe = InformeMejora.objects.create(desde=desde, hasta=hasta, senales=datos, resumen=resumen, con_ia=con_ia)
        for s in sugerencias:
            Sugerencia.objects.create(informe=informe, titulo=s["titulo"][:200], detalle=s.get("detalle", ""),
                                      area=s.get("area", "")[:60])
    if enviar:
        para = destinatarios()
        if para:
            from tickets.notificaciones import _enviar
            _enviar(f"Informe de mejora · {desde:%d/%m} al {hasta:%d/%m/%Y}", cuerpo_correo(informe), para)
            informe.enviado_a = ", ".join(para)[:500]
            informe.save(update_fields=["enviado_a"])
    return informe
