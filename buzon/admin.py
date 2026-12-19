from django.contrib import admin

from .models import CorreoCliente, CuentaMonitoreo, EstadoBuzon, NovedadMonitoreo, ReporteMonitoreo


@admin.register(CorreoCliente)
class CorreoClienteAdmin(admin.ModelAdmin):
    list_display = ("recibido", "remitente", "asunto", "empresa", "clase", "estado", "mensajes", "ticket")
    list_filter = ("estado", "clase")
    search_fields = ("remitente", "remitente_nombre", "asunto")
    raw_id_fields = ("empresa", "ticket", "gestionado_por")


@admin.register(EstadoBuzon)
class EstadoBuzonAdmin(admin.ModelAdmin):
    list_display = ("carpeta", "revisado", "ultimo_uid", "error")


@admin.register(ReporteMonitoreo)
class ReporteMonitoreoAdmin(admin.ModelAdmin):
    list_display = ("fecha", "origen", "archivo", "filas", "nuevas", "repetidas", "sin_sede", "creado")
    list_filter = ("origen",)


@admin.register(NovedadMonitoreo)
class NovedadMonitoreoAdmin(admin.ModelAdmin):
    list_display = ("ultima_fecha", "cuenta", "observacion", "sede", "estado", "veces", "ticket")
    list_filter = ("estado", "emparejado")
    search_fields = ("cuenta", "observacion", "abonado")
    raw_id_fields = ("sede", "empresa", "ticket", "reporte", "gestionado_por")


@admin.register(CuentaMonitoreo)
class CuentaMonitoreoAdmin(admin.ModelAdmin):
    list_display = ("nombre", "sede", "creado")
    search_fields = ("nombre",)
    raw_id_fields = ("sede",)
