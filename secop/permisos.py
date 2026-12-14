"""Quién entra al módulo SECOP: comercial, administrativa, dirección y la coordinación técnica (Coordinador TIC).

El módulo solo revisa y recomienda: postularse a un proceso lo hace una persona en la plataforma del SECOP.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied


def ve_secop(usuario):
    """True para quien prepara ofertas a entidades públicas: comercial, administrativa, dirección y Coordinador TIC."""
    if not getattr(usuario, "is_authenticated", False):
        return False
    return bool(usuario.ve_comercial or usuario.es_coordinador)


def secop_requerido(vista):
    """Deja pasar solo a quien ve el módulo SECOP (si no, 403)."""
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not ve_secop(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    envoltura.__doc__ = (vista.__doc__ or "") + "\n\n    Permiso: comercial, administrativa, dirección o Coordinador TIC."
    return envoltura
