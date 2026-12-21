"""El resumen diario del asistente (18/12/2026): la lista de lo que conviene programar, por correo, cada mañana.

Antes de las 8 a. m. el comando ``resumen_diario`` revisa el buzón del Coordinador TIC (correos de clientes y reporte
de la central de monitoreo) y envía, solo en forma de lista, las actividades que hay que poner en el cronograma de la
semana que viene (buzon/programar.py): lo que el cliente y la central reportan de la misma sede sale una sola vez.

Destinatarios: los correos de ASISTENTE_RESUMEN_PARA (separados por comas), por ejemplo un correo personal para
verlo sin entrar a la plataforma; si no existe, los coordinadores activos. El correo sale con la plantilla con
diseño de la plataforma (tickets.notificaciones._enviar), como todos los avisos. Si no hay nada por programar, no
se envía nada (salvo que se pida con ``siempre``).
"""
import os

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Usuario
from buzon.programar import por_programar, proximo_lunes

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def destinatarios():
    propios = [c.strip() for c in os.environ.get("ASISTENTE_RESUMEN_PARA", "").split(",") if c.strip()]
    if propios:
        return propios
    return [u.email for u in Usuario.coordinadores() if u.email]


def asunto(lista, hoy):
    cuantas = f"{len(lista)} actividad{'es' if len(lista) != 1 else ''}" if lista else "nada nuevo"
    return f"Por programar · {DIAS[hoy.weekday()]} {hoy:%d/%m} · {cuantas}"


def cuerpo(lista, hoy):
    lunes = proximo_lunes(hoy)
    if lista:
        lineas = [f"Estas son las actividades que conviene programar en el cronograma de la semana del lunes "
                  f"{lunes:%d/%m}. Lo que reportan a la vez el cliente y la central de monitoreo sale en un solo "
                  "renglón.", ""]
        lineas += [f"{n}. {r.renglon()}" for n, r in enumerate(lista, 1)]
    else:
        lineas = [f"Hoy no hay nada nuevo por programar para la semana del lunes {lunes:%d/%m}: ni correos de clientes "
                  "por revisar, ni fallas de la central sin ticket, ni tickets listos sin visita."]
    lineas += ["", f"{settings.SITIO_URL.rstrip('/')}{reverse('cronograma:semana')}?d={lunes.isoformat()}", "",
               "— Asistente del Coordinador TIC · JANOTEC"]
    return "\n".join(lineas)


def enviar(hoy=None, siempre=False):
    """Arma la lista y la envía. Devuelve (lista, destinatarios a los que se envió)."""
    from tickets.notificaciones import _enviar

    hoy = hoy or timezone.localdate()
    lista = por_programar(hoy)
    para = destinatarios()
    if para and (lista or siempre):
        _enviar(asunto(lista, hoy), cuerpo(lista, hoy), para)
        return lista, para
    return lista, []
