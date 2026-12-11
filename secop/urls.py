from django.urls import path

from . import views

app_name = "secop"

urlpatterns = [
    path("", views.procesos, name="procesos"),
    path("traer/", views.traer, name="traer"),
    path("agregar/", views.agregar, name="agregar"),
    path("proceso/<int:pk>/", views.proceso, name="proceso"),
    path("proceso/<int:pk>/revisar/", views.revisar, name="revisar"),
    path("documento/<int:pk>/quitar/", views.borrar_documento, name="borrar_documento"),
    path("perfil/", views.perfil, name="perfil"),
    path("perfil/<str:lista>/nuevo/", views.perfil_item, name="perfil_nuevo"),
    path("perfil/<str:lista>/<int:pk>/", views.perfil_item, name="perfil_item"),
    path("lo-que-nos-falta/", views.brechas, name="brechas"),
    path("lo-que-nos-falta/<int:pk>/", views.brecha, name="brecha"),
]
