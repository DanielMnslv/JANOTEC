"""Quién ve los correos de clientes: el Coordinador TIC (casilla de coordinador) y el superusuario."""
from functools import wraps

from django.core.exceptions import PermissionDenied


def ve_correos(usuario):
    return bool(getattr(usuario, "is_authenticated", False) and usuario.es_coordinador)


def correos_requerido(vista):
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not ve_correos(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return envoltura


def por_revisar():
    """Cuántas conversaciones esperan revisión (para el menú y «Mi día»). Si la tabla aún no existe, 0."""
    from django.db import DatabaseError

    from .models import CorreoCliente
    try:
        return CorreoCliente.objects.filter(estado=CorreoCliente.Estado.NUEVO).count()
    except DatabaseError:
        return 0
