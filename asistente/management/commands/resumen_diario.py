"""Resumen diario del asistente del Coordinador TIC: lo que hay que programar, en lista, por correo.

Programarlo todos los días antes de las 8 a. m. (hora de Colombia), por ejemplo a las 7:30:
    30 7 * * *  cd /ruta/del/proyecto && python manage.py resumen_diario

Primero revisa el buzón (como ``revisar_buzon``), así entran los correos y el reporte de la central de la noche.
--simular muestra la lista en pantalla sin revisar el buzón ni enviar nada.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand

from asistente import resumen


class Command(BaseCommand):
    help = "Revisa el buzón y envía la lista de actividades por programar la semana que viene, sin repetir."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="Solo mostrar la lista, sin revisar ni enviar.")
        parser.add_argument("--sin-buzon", action="store_true", help="No revisar el buzón antes de armar la lista.")
        parser.add_argument("--siempre", action="store_true", help="Enviar el correo aunque no haya nada por programar.")

    def handle(self, *args, **opciones):
        if not (opciones["simular"] or opciones["sin_buzon"]):
            try:
                call_command("revisar_buzon", stdout=self.stdout, stderr=self.stderr)
            except Exception as error:  # noqa: BLE001 — sin buzón la lista igual sale con lo que ya hay
                self.stderr.write(f"No se pudo revisar el buzón ({error}); la lista sale con lo que ya estaba.")
        if opciones["simular"]:
            from buzon.programar import por_programar
            from django.utils import timezone
            hoy = timezone.localdate()
            lista = por_programar(hoy)
            self.stdout.write(f"{resumen.asunto(lista, hoy)}\n\n{resumen.cuerpo(lista, hoy)}\n")
            self.stdout.write(f"Destinatarios: {', '.join(resumen.destinatarios()) or 'ninguno'}.")
            return
        lista, para = resumen.enviar(siempre=opciones["siempre"])
        if para:
            self.stdout.write(self.style.SUCCESS(f"{len(lista)} por programar. Enviado a: {', '.join(para)}."))
        else:
            self.stdout.write(f"{len(lista)} por programar. No se envió correo "
                              f"({'no hay destinatarios' if not resumen.destinatarios() else 'no hay nada nuevo'}).")
