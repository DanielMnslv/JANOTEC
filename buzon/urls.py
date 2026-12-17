from django.urls import path

from . import views

app_name = "buzon"

urlpatterns = [
    path("", views.bandeja, name="bandeja"),
    path("<int:pk>/", views.correo, name="correo"),
    path("<int:pk>/crear-ticket/", views.crear_ticket, name="crear_ticket"),
    path("<int:pk>/gestionar/", views.gestionar, name="gestionar"),
]
