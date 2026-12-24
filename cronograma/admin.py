from django.contrib import admin

from .models import (Actividad, DocumentoPersonal, EjecucionMantenimiento, EquipoInstalado, PlanMantenimiento, ReporteHorasExtra,
                     SolicitudViaticos)


@admin.register(Actividad)
class ActividadAdmin(admin.ModelAdmin):
    list_display = ("fecha", "hora_inicio", "cliente", "sede", "tipo", "autorizacion", "ticket")
    list_filter = ("tipo", "autorizacion", "fecha")
    search_fields = ("cliente", "sede", "actividad", "ticket__radicado")
    filter_horizontal = ("encargados",)
    raw_id_fields = ("ticket",)


@admin.register(ReporteHorasExtra)
class ReporteHorasExtraAdmin(admin.ModelAdmin):
    list_display = ("colaborador", "fecha", "rol", "hora_salida", "hora_llegada", "duracion", "cliente", "validacion")
    list_filter = ("validacion", "rol", "salida_tardia", "llegada_tardia", "colaborador", "fecha")
    search_fields = ("cliente",)


@admin.register(DocumentoPersonal)
class DocumentoPersonalAdmin(admin.ModelAdmin):
    list_display = ("usuario", "tipo", "vigente_hasta", "actual", "subido")
    list_filter = ("tipo", "actual")
    search_fields = ("usuario__first_name", "usuario__last_name", "usuario__username")


@admin.register(SolicitudViaticos)
class SolicitudViaticosAdmin(admin.ModelAdmin):
    list_display = ("numero", "fecha", "destino", "para_texto", "conceptos_texto", "estado", "valor_entregado")
    list_filter = ("estado", "para_sst", "para_tecnicos", "fecha")
    search_fields = ("destino", "personas", "ticket__radicado")
    raw_id_fields = ("ticket", "actividad")


class EjecucionMantenimientoInline(admin.TabularInline):
    model = EjecucionMantenimiento
    extra = 0
    raw_id_fields = ("ticket",)


@admin.register(PlanMantenimiento)
class PlanMantenimientoAdmin(admin.ModelAdmin):
    list_display = ("sede", "sistema", "frecuencia", "proxima", "con_contrato", "activo")
    list_filter = ("sistema", "frecuencia", "con_contrato", "activo")
    search_fields = ("sede__nombre", "sede__empresa__razon_social", "detalle", "contrato")
    raw_id_fields = ("sede",)
    inlines = [EjecucionMantenimientoInline]


@admin.register(EquipoInstalado)
class EquipoInstaladoAdmin(admin.ModelAdmin):
    """Equipos instalados en las sedes (se cargan en «Clientes y sedes»; aquí solo para consultar o corregir)."""
    list_display = ("tipo", "marca", "modelo", "serial", "sede", "sistema", "propiedad", "estado")
    list_filter = ("sistema", "propiedad", "estado")
    search_fields = ("tipo", "marca", "modelo", "serial", "placa", "sede__nombre", "sede__empresa__razon_social")
    raw_id_fields = ("sede", "creado_por")


from .models import PicoPlaca  # noqa: E402


@admin.register(PicoPlaca)
class PicoPlacaAdmin(admin.ModelAdmin):
    list_display = ("ciudad", "decreto", "desde", "hasta", "franjas", "aprobada", "propuesta_ia")
    list_filter = ("aprobada", "ciudad")
