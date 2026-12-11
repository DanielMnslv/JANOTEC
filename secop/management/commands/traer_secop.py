"""Trae del SECOP II los procesos abiertos que coinciden con el perfil. Para programarlo (cron) una vez al día:

    python manage.py traer_secop --dias 3

No usa la API de Claude ni gasta saldo: solo consulta datos.gov.co y calcula la afinidad.
"""
from django.core.management.base import BaseCommand, CommandError

from secop import datos_abiertos


class Command(BaseCommand):
    help = "Trae los procesos abiertos del SECOP II que coinciden con el perfil de la empresa."

    def add_arguments(self, parser):
        parser.add_argument("--dias", type=int, default=15, help="Publicados en los últimos N días (por defecto 15).")

    def handle(self, *args, **opciones):
        try:
            nuevos, actualizados = datos_abiertos.traer(dias=max(1, opciones["dias"]))
        except datos_abiertos.DatosNoDisponibles as e:
            raise CommandError(str(e))
        self.stdout.write(self.style.SUCCESS(f"{nuevos} procesos nuevos, {actualizados} actualizados."))
