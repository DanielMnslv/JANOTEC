from django.urls import path

from . import views, views_monitoreo

app_name = "buzon"

urlpatterns = [
    path("", views.bandeja, name="bandeja"),
    path("<int:pk>/", views.correo, name="correo"),
    path("<int:pk>/crear-ticket/", views.crear_ticket, name="crear_ticket"),
    path("<int:pk>/gestionar/", views.gestionar, name="gestionar"),
    # 26/12/2026: propuestas que se enviaron a los clientes por correo
    path("propuestas/", views.propuestas, name="propuestas"),
    path("propuestas/<int:pk>/pdf/", views.propuesta_pdf, name="propuesta_pdf"),
    path("propuestas/<int:pk>/gestionar/", views.propuesta_gestionar, name="propuesta_gestionar"),
    # 18/12/2026: reporte diario de la central de monitoreo
    path("monitoreo/", views_monitoreo.tablero, name="monitoreo"),
    path("monitoreo/subir/", views_monitoreo.subir, name="monitoreo_subir"),
    path("monitoreo/reporte/<int:pk>/", views_monitoreo.reporte, name="reporte"),
    path("monitoreo/radicar/", views_monitoreo.radicar, name="monitoreo_radicar"),
    path("monitoreo/novedad/<int:pk>/", views_monitoreo.gestionar, name="novedad_gestionar"),
]
