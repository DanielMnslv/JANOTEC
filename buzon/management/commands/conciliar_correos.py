"""Marca como «Ya gestionado» los correos de clientes por revisar cuyo pedido ya tiene ticket (buzon/conciliar.py).

    manage.py conciliar_correos            # marca y muestra cada uno con su ticket y el motivo
    manage.py conciliar_correos --simular  # solo muestra qué marcaría
"""
from django.core.management.base import BaseCommand

from buzon.conciliar import conciliar
from buzon.models import CorreoCliente


class Command(BaseCommand):
    help = "Saca de «por revisar» los correos de clientes que ya tienen ticket."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true")

    def handle(self, *args, simular=False, **opciones):
        hechos = conciliar(simular=simular)
        for c, t, motivo in hechos:
            self.stdout.write(f"  {c.recibido:%d/%m} «{c.asunto[:70]}» → {t.radicado} · {motivo}")
        quedan = CorreoCliente.objects.filter(estado=CorreoCliente.Estado.NUEVO).count() - (len(hechos) if simular else 0)
        self.stdout.write(self.style.SUCCESS(f"{'[simulación] ' if simular else ''}{len(hechos)} marcado(s) como gestionado(s); "
                                             f"quedan {quedan} por revisar."))
