from django.contrib import admin

from .models import (Brecha, Certificacion, CodigoUNSPSC, DocumentoProceso, EjecucionAutomatica, Evaluacion,
                     ExperienciaContrato, PerfilEmpresa, PersonalClave, Proceso, RequisitoEvaluado)


class CodigoInline(admin.TabularInline):
    model = CodigoUNSPSC
    extra = 0


@admin.register(PerfilEmpresa)
class PerfilEmpresaAdmin(admin.ModelAdmin):
    inlines = [CodigoInline]


admin.site.register([ExperienciaContrato, Certificacion, PersonalClave, DocumentoProceso])


@admin.register(Proceso)
class ProcesoAdmin(admin.ModelAdmin):
    list_display = ["id_proceso", "entidad", "departamento", "precio_base", "fecha_cierre", "afinidad", "seguimiento"]
    list_filter = ["seguimiento", "departamento"]
    search_fields = ["id_proceso", "entidad", "descripcion"]


class RequisitoInline(admin.TabularInline):
    model = RequisitoEvaluado
    extra = 0


@admin.register(Evaluacion)
class EvaluacionAdmin(admin.ModelAdmin):
    list_display = ["proceso", "creada", "veredicto", "modelo", "tokens_entrada", "tokens_salida"]
    inlines = [RequisitoInline]


@admin.register(Brecha)
class BrechaAdmin(admin.ModelAdmin):
    list_display = ["nombre", "categoria", "estado", "responsable", "fecha_meta"]
    list_filter = ["estado", "categoria"]


@admin.register(EjecucionAutomatica)
class EjecucionAutomaticaAdmin(admin.ModelAdmin):
    list_display = ["inicio", "nuevos", "documentos", "revisados", "pendientes"]
