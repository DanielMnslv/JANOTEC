from django.contrib import admin

from .models import CorreoCliente, EstadoBuzon


@admin.register(CorreoCliente)
class CorreoClienteAdmin(admin.ModelAdmin):
    list_display = ("recibido", "remitente", "asunto", "empresa", "clase", "estado", "mensajes", "ticket")
    list_filter = ("estado", "clase")
    search_fields = ("remitente", "remitente_nombre", "asunto")
    raw_id_fields = ("empresa", "ticket", "gestionado_por")


@admin.register(EstadoBuzon)
class EstadoBuzonAdmin(admin.ModelAdmin):
    list_display = ("carpeta", "revisado", "ultimo_uid", "error")
