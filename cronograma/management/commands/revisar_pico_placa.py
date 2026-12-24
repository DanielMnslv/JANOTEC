"""Busca con la IA (y búsqueda web) los decretos de pico y placa y deja como propuesta lo que haya cambiado.

Corre todos los días a las 5:45 a. m. (cron) y revisa los municipios que toca (ver picoplaca.ciudades_a_revisar):
la ciudad base, los destinos de las visitas con vehículo y todos los municipios con sedes activas, cada uno con su plazo.
Máximo PICO_PLACA_MAX_DIARIO consultas por día (8). --forzar revisa todo sin plazos (hasta 25).
Cada municipio es una consulta corta a Claude con búsqueda web. Sin PICOPLACA_API_KEY (o ASISTENTE_API_KEY) no hace nada.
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
        if ciudad:
            ciudades = ciudad
        elif forzar:
            ciudades = picoplaca.ciudades_a_revisar(hoy, maximo=25, todas=True)
        else:
            ciudades = picoplaca.ciudades_a_revisar(hoy)
        if not ciudades:
            self.stdout.write("Pico y placa: hoy no hay municipios por revisar.")
            return
        for nombre, texto, _ in picoplaca.revisar_con_ia(ciudades, hoy):
            self.stdout.write(f"  {nombre}: {texto}")
        self.stdout.write(self.style.SUCCESS(f"Pico y placa revisado: {len(ciudades)} ciudad(es)."))
