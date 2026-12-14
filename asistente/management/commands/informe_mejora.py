"""Informe de mejora semanal del asistente del Coordinador TIC.

Programarlo los lunes a las 7 a. m., por ejemplo:
    0 7 * * 1  cd /ruta/del/proyecto && python manage.py informe_mejora

--simular muestra el informe en pantalla sin guardarlo ni enviarlo (y sin gastar IA).
"""
from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from asistente import informe, respuestas, senales


class Command(BaseCommand):
    help = "Arma el informe de mejora de los últimos 7 días, lo guarda y lo envía a los coordinadores."

    def add_arguments(self, parser):
        parser.add_argument("--desde", help="Fecha inicial AAAA-MM-DD (por defecto, hace 7 días).")
        parser.add_argument("--hasta", help="Fecha final AAAA-MM-DD (por defecto, ayer).")
        parser.add_argument("--simular", action="store_true", help="Solo mostrar, sin guardar, enviar ni usar IA.")
        parser.add_argument("--sin-correo", action="store_true", help="Guardar el informe sin enviarlo.")

    def handle(self, *args, **opciones):
        try:
            hasta = date.fromisoformat(opciones["hasta"]) if opciones["hasta"] else timezone.localdate() - timedelta(days=1)
            desde = date.fromisoformat(opciones["desde"]) if opciones["desde"] else hasta - timedelta(days=6)
        except ValueError:
            raise CommandError("Las fechas van como AAAA-MM-DD.")
        if desde > hasta:
            raise CommandError("La fecha inicial es posterior a la final.")
        if opciones["simular"]:
            datos = senales.resumen_periodo(desde, hasta)
            resumen, sugerencias = respuestas.informe_sin_ia(datos)
            self.stdout.write(f"Periodo: {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}\n\n{resumen}\n")
            for n, s in enumerate(sugerencias, 1):
                self.stdout.write(f"{n}. {s['titulo']} ({s['area']})\n   {s['detalle']}")
            self.stdout.write(f"\nIA {'activada' if respuestas.ia_disponible() else 'sin activar'} "
                              f"(ASISTENTE_API_KEY). Destinatarios: {', '.join(informe.destinatarios()) or 'ninguno'}.")
            return
        resultado = informe.generar(desde, hasta, enviar=not opciones["sin_correo"])
        self.stdout.write(self.style.SUCCESS(
            f"Informe {resultado.pk} guardado ({'con' if resultado.con_ia else 'sin'} IA, "
            f"{resultado.sugerencias.count()} sugerencias). Enviado a: {resultado.enviado_a or 'nadie'}."))
