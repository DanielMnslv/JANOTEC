"""Tarea diaria: alerta de propuestas que llevan una semana sin respuesta del cliente (comercial/sin_respuesta.py)."""
from django.core.management.base import BaseCommand

from comercial.sin_respuesta import avisar


class Command(BaseCommand):
    help = "Avisa las propuestas enviadas que llevan 7 días o más sin respuesta del cliente."

    def handle(self, *args, **opciones):
        avisadas = avisar()
        self.stdout.write(f"Propuestas avisadas: {len(avisadas)}")
