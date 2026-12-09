"""Propuestas enviadas que llevan una semana sin respuesta del cliente (09/12/2026).

De la respuesta a la propuesta depende que el proceso siga, así que a los 7 días sin respuesta:

* sale un correo de alerta a quienes siguen las propuestas (usuario con «sigue las propuestas sin respuesta»,
  hoy Sindy Tatiana Medina) y se repite cada 7 días mientras siga sin respuesta;
* aparece un aviso grande en rojo arriba de todas las páginas para esas personas (y para el administrador).

Se revisa con ``manage.py avisar_propuestas_sin_respuesta`` (tarea diaria del servidor) y, como red de seguridad,
al abrir «Mi día» y la bandeja comercial.
"""
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

DIAS = 7
INTERVALO_SEGUNDOS = 10 * 60


def _desde(version):
    """Desde cuándo la tiene el cliente: la fecha de envío o, si la entregó el asesor, la de entrega."""
    if version.por_comercial and version.entregada_cliente:
        return timezone.make_aware(timezone.datetime.combine(version.entregada_cliente, timezone.datetime.min.time()))
    return version.enviada


def pendientes(ahora=None):
    """[(version, días)] de las propuestas que el cliente tiene hace 7 días o más sin responder, más antiguas primero."""
    from accounts.prueba import es_nombre_prueba
    from comercial.models import FichaComercial, PropuestaVersion

    ahora = ahora or timezone.now()
    salida = []
    versiones = (PropuestaVersion.objects.filter(estado=PropuestaVersion.Estado.ENVIADA,
                                                 ficha__etapa=FichaComercial.Etapa.ENVIADA)
                 .select_related("ficha__ticket__empresa", "ficha__comercial"))
    for v in versiones:
        if v.por_entregar or v.ficha.version_actual != v or es_nombre_prueba(v.ficha.ticket.empresa.razon_social):
            continue
        dias = (ahora - _desde(v)).days
        if dias >= DIAS:
            salida.append((v, dias))
    return sorted(salida, key=lambda x: -x[1])


def responsables():
    from accounts.models import Usuario

    return list(Usuario.objects.filter(is_active=True, sigue_propuestas=True).exclude(email="")
                .values_list("email", flat=True))


def avisar(ahora=None):
    """Envía la alerta de las que cumplen 7 días (o una semana más desde el último aviso). Devuelve las avisadas."""
    from tickets import notificaciones as notif

    ahora = ahora or timezone.now()
    nuevas = [(v, d) for v, d in pendientes(ahora)
              if not v.aviso_sin_respuesta or ahora - v.aviso_sin_respuesta >= timedelta(days=DIAS)]
    destinos = responsables()
    if not nuevas or not destinos:
        return []
    sitio = settings.SITIO_URL.rstrip("/")
    datos = []
    for v, d in nuevas:
        t = v.ficha.ticket
        datos.append((f"{t.radicado} · {d} días", f"{t.empresa} · {v.codigo or f'versión {v.numero}'}"
                      f" · enviada el {timezone.localtime(_desde(v)):%d/%m/%Y}"
                      + (f" · asesor {v.ficha.comercial.get_full_name() or v.ficha.comercial}" if v.ficha.comercial else "")))
    n = len(nuevas)
    notif.enviar_al_cliente(
        f"⚠ URGENTE · {n} propuesta{'s' if n != 1 else ''} sin respuesta del cliente hace más de {DIAS} días",
        destinos, f"{n} propuesta{'s' if n != 1 else ''} sin respuesta del cliente",
        [f"Estas propuestas se enviaron hace {DIAS} días o más y el cliente todavía no ha respondido. De su respuesta "
         "depende que el proceso continúe: comuníquese con el cliente (o con el asesor) y registre la respuesta en la "
         "plataforma."],
        estado="Urgente", urgente=True, datos=datos,
        aviso="Mientras sigan sin respuesta, esta alerta se repite cada semana y aparece en rojo en la plataforma.",
        boton=("Ver las propuestas enviadas", f"{sitio}{reverse('comercial:bandeja')}?vista=enviada"),
        firma="Plataforma de soporte",
    )
    for v, _d in nuevas:
        type(v).objects.filter(pk=v.pk).update(aviso_sin_respuesta=ahora)
    return nuevas


def revisar_si_toca():
    """Revisa la alerta si no se ha hecho en los últimos 10 minutos (red de seguridad de la tarea diaria)."""
    if cache.add("comercial:propuestas_sin_respuesta", True, INTERVALO_SEGUNDOS):
        try:
            avisar()
        except Exception:  # noqa: BLE001 — nunca tumba la página
            import logging
            logging.getLogger(__name__).exception("No se pudo revisar las propuestas sin respuesta")


def para_aviso(usuario):
    """Las propuestas sin respuesta que se le muestran en rojo arriba de la página a esta persona (o [])."""
    if not getattr(usuario, "is_authenticated", False) or not (usuario.sigue_propuestas or usuario.is_superuser):
        return []
    return pendientes()
