"""Busca con la IA (y búsqueda web) los decretos de pico y placa y deja como propuesta lo que haya cambiado.

Corre todos los días a las 5:45 a. m. (cron), pero solo consulta:
  - los lunes, o
  - cualquier día en que la ciudad base no tenga regla para los próximos 14 días (p. ej. en enero, esperando el
    decreto nuevo), o
  - con --forzar.
Cada ciudad es una consulta corta a Claude con búsqueda web. Sin PICOPLACA_API_KEY (o ASISTENTE_API_KEY) no hace nada.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from cronograma import picoplaca


class Command(BaseCommand):
    help = "Revisa con IA los decretos de pico y placa y propone las reglas que cambiaron."

    def add_arguments(self, parser):
        parser.add_argument("--forzar", action="store_true", help="Consultar aunque hoy no toque.")
        parser.add_argument("--ciudad", action="append", help="Solo estas ciudades (se puede repetir).")

    def handle(self, *args, forzar=False, ciudad=None, **opts):
        hoy = timezone.localdate()
        if not picoplaca.clave():
            self.stdout.write("Pico y placa: sin clave de IA (PICOPLACA_API_KEY); no se consulta.")
            return
        if not (forzar or ciudad or hoy.weekday() == 0 or picoplaca.falta_regla_base(hoy)):
            self.stdout.write("Pico y placa: hoy no toca revisar (solo lunes o mientras falte la regla de la ciudad base).")
            return
        ciudades = ciudad or picoplaca.ciudades_a_revisar(hoy)
        for nombre, texto, _ in picoplaca.revisar_con_ia(ciudades, hoy):
            self.stdout.write(f"  {nombre}: {texto}")
        self.stdout.write(self.style.SUCCESS(f"Pico y placa revisado: {len(ciudades)} ciudad(es)."))
