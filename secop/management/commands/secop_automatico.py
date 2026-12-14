"""Busca en el SECOP II, baja los documentos que se puedan y revisa solo los procesos afines. Para programarlo
(tarea programada de Plesk o cron), por ejemplo todos los días a las 6:00 a. m.:

    python manage.py secop_automatico

Con --sin-revision solo trae procesos y documentos, sin usar la API de Claude. Detalle en secop/automatico.py.
"""
from django.core.management.base import BaseCommand

from secop import automatico


class Command(BaseCommand):
    help = "Búsqueda y revisión automática de procesos del SECOP II."

    def add_arguments(self, parser):
        parser.add_argument("--dias", type=int, default=3,
                            help="Procesos publicados en los últimos N días (por defecto 3).")
        parser.add_argument("--sin-revision", action="store_true", help="Solo traer procesos y documentos.")

    def handle(self, *args, **opciones):
        ejecucion = automatico.correr(dias=max(1, opciones["dias"]), revisar=not opciones["sin_revision"],
                                      salida=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(
            f"{ejecucion.nuevos} procesos nuevos, {ejecucion.actualizados} actualizados, "
            f"{ejecucion.documentos} documentos bajados, {ejecucion.revisados} revisados, "
            f"{ejecucion.pendientes} pendientes."))
