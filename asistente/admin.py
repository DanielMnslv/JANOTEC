from django.contrib import admin

from .models import Consulta, InformeMejora, NotaAprendida, Sugerencia


@admin.register(NotaAprendida)
class NotaAprendidaAdmin(admin.ModelAdmin):
    list_display = ("titulo", "modulo", "activa", "actualizada")
    list_filter = ("modulo", "activa")
    search_fields = ("titulo", "texto")


@admin.register(Consulta)
class ConsultaAdmin(admin.ModelAdmin):
    list_display = ("pregunta", "usuario", "con_ia", "utilidad", "creada")
    list_filter = ("con_ia", "utilidad")
    search_fields = ("pregunta", "respuesta")


class SugerenciaInline(admin.TabularInline):
    model = Sugerencia
    extra = 0


@admin.register(InformeMejora)
class InformeMejoraAdmin(admin.ModelAdmin):
    list_display = ("__str__", "con_ia", "enviado_a", "creado")
    inlines = [SugerenciaInline]
