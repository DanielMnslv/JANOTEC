from django.urls import path

from . import views

app_name = "asistente"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("preguntar/", views.preguntar, name="preguntar"),
    path("consulta/<int:pk>/valorar/", views.valorar, name="valorar"),
    path("informe/nuevo/", views.generar_informe, name="generar_informe"),
    path("informe/<int:pk>/", views.informe, name="informe"),
    path("sugerencia/<int:pk>/", views.sugerencia, name="sugerencia"),
    path("aprendido/nuevo/", views.nota, name="nota_nueva"),
    path("aprendido/<int:pk>/", views.nota, name="nota"),
    path("aprendido/<int:pk>/borrar/", views.nota_borrar, name="nota_borrar"),
]
