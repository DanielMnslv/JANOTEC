"""Quién entra al asistente: la coordinación técnica (Coordinador TIC) y Dirección.

El asistente solo revisa, explica y propone. No cambia tickets, no envía nada a clientes y no toca la configuración.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied


def ve_asistente(usuario):
    """True para el Coordinador TIC (casilla de coordinador o superusuario) y para Dirección."""
    if not getattr(usuario, "is_authenticated", False):
        return False
    return bool(usuario.es_coordinador or usuario.es_direccion)


def asistente_requerido(vista):
    """Deja pasar solo a quien ve el asistente (si no, 403)."""
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not ve_asistente(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return envoltura
