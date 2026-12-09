"""Borrar todo lo de PRUEBA antes de usar la plataforma en real (09/12/2026).

Qué cuenta como prueba (y nada más):
    * Usuarios cuyo nombre de usuario empieza por «prueba.» o termina en «.prueba» (nunca un superusuario).
    * Clientes cuya razón social empieza por «PRUEBA» o «ZZ PRUEBAS», con sus sedes, tickets, actas, visitas,
      propuestas y todo lo que cuelga de ellos.
    * Proveedores, productos, ítems del catálogo y equipos con placa cuyo nombre empieza por «PRUEBA».

La pantalla primero SIMULA: hace el borrado dentro de una transacción que se deshace, así los números que muestra son
exactamente los que se borrarían. Al confirmar, saca un respaldo completo de la base (respaldos/*.json.gz) y borra.
Solo un superusuario la puede usar.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import ProtectedError, Q, RestrictedError
from django.shortcuts import redirect, render

CONFIRMACION = "BORRAR PRUEBAS"


class _Simulacion(Exception):
    """Se lanza al final de la simulación para deshacer todo."""


def _pasos():
    """[(qué es, queryset)] en un orden en que nada protegido queda estorbando."""
    from accounts.models import Empresa, Usuario
    from comercial.models import ItemCatalogo
    from cronograma.models import EquipoInstalado, ReporteHorasExtra
    from inventario.models import (Activo, CodigoActivo, CotizacionProveedor, GarantiaProveedor, Insumo, ItemSolicitud,
                                   MovimientoInsumo, OrdenCompra, Proveedor)
    from tickets.models import ActaSoporte, Ticket

    usuarios = Usuario.objects.filter(Q(username__istartswith="prueba.") | Q(username__iendswith=".prueba"),
                                      is_superuser=False)
    empresas = Empresa.objects.filter(Q(razon_social__istartswith="PRUEBA") | Q(razon_social__istartswith="ZZ PRUEBAS"))
    proveedores = Proveedor.objects.filter(razon_social__istartswith="PRUEBA")
    insumos = Insumo.objects.filter(Q(codigo__istartswith="PRUEBA") | Q(descripcion__istartswith="PRUEBA"))
    activos = Activo.objects.filter(Q(placa__istartswith="PRUEBA") | Q(marca__iexact="PRUEBA")
                                    | Q(descripcion__istartswith="PRUEBA"))
    return [
        ("Tickets del cliente PRUEBA o radicados por usuarios de prueba",
         Ticket.objects.filter(Q(empresa__in=empresas) | Q(solicitante__in=usuarios))),
        ("Actas del cliente PRUEBA", ActaSoporte.objects.filter(empresa__in=empresas)),
        ("Órdenes de compra a proveedores PRUEBA", OrdenCompra.objects.filter(proveedor__in=proveedores)),
        ("Cotizaciones de proveedores PRUEBA", CotizacionProveedor.objects.filter(proveedor__in=proveedores)),
        ("Garantías de equipos PRUEBA", GarantiaProveedor.objects.filter(activo__in=activos)),
        ("Movimientos de productos PRUEBA", MovimientoInsumo.objects.filter(insumo__in=insumos)),
        ("Líneas de solicitudes con productos PRUEBA", ItemSolicitud.objects.filter(insumo__in=insumos)),
        ("Productos PRUEBA", insumos),
        ("Equipos con placa PRUEBA", activos),
        ("Códigos de equipos PRUEBA", CodigoActivo.objects.filter(Q(marca__iexact="PRUEBA") | Q(codigo__istartswith="PRUEBA"))),
        ("Ítems del catálogo PRUEBA", ItemCatalogo.objects.filter(descripcion__istartswith="PRUEBA")),
        ("Proveedores PRUEBA", proveedores),
        ("Horas extras de usuarios de prueba", ReporteHorasExtra.objects.filter(colaborador__in=usuarios)),
        ("Equipos instalados en sedes PRUEBA", EquipoInstalado.objects.filter(sede__empresa__in=empresas)),
        ("Usuarios de prueba", usuarios),
        ("Clientes PRUEBA (con sus sedes y contactos)", empresas),
    ]


def ejecutar():
    """Borra paso a paso. Devuelve [(qué es, total borrado, {modelo: cantidad})]. Lanza ProtectedError si algo real
    depende de algo de prueba (entonces no se borra nada, porque se llama dentro de una transacción)."""
    resultado = []
    for nombre, qs in _pasos():
        total, por_modelo = qs.delete()
        resultado.append((nombre, total, {m.split(".")[-1]: n for m, n in por_modelo.items() if n}))
    return resultado


def simular():
    """(resultado, error): lo que se borraría, sin borrar nada."""
    resultado, error = [], ""
    try:
        with transaction.atomic():
            resultado = ejecutar()
            raise _Simulacion
    except _Simulacion:
        pass
    except (ProtectedError, RestrictedError) as e:
        objetos = list(getattr(e, "protected_objects", None) or getattr(e, "restricted_objects", None) or [])[:5]
        error = "Hay datos reales que dependen de datos de prueba: " + "; ".join(f"{o._meta.verbose_name}: {o}" for o in objetos)
    return resultado, error


@login_required
def borrar_pruebas(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    if request.method == "POST":
        if request.POST.get("confirmacion", "").strip().upper() != CONFIRMACION:
            messages.error(request, f"Para borrar escriba exactamente «{CONFIRMACION}».")
            return redirect("borrar_pruebas")
        from pathlib import Path

        from django.conf import settings

        from tickets.management.commands.limpiar_pruebas import Command as Limpiar

        archivo = Limpiar().respaldar(Path(settings.BASE_DIR) / "respaldos")
        try:
            with transaction.atomic():
                resultado = ejecutar()
        except (ProtectedError, RestrictedError):
            messages.error(request, "No se borró nada: hay datos reales que dependen de datos de prueba.")
            return redirect("borrar_pruebas")
        total = sum(t for _n, t, _d in resultado)
        messages.success(request, f"Listo: se borraron {total} registros de prueba. Respaldo completo antes de borrar: "
                                  f"{archivo.name} (carpeta respaldos del servidor).")
        return redirect("borrar_pruebas")
    resultado, error = simular()
    return render(request, "accounts/borrar_pruebas.html", {
        "resultado": resultado, "error": error, "total": sum(t for _n, t, _d in resultado),
        "confirmacion": CONFIRMACION})
