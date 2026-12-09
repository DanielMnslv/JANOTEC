from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from cronograma.models import EquipoInstalado

from .models import ActaSoporte, EquipoActa
from .tests import ActaBase


class HistorialActaTests(ActaBase):
    def test_muestra_visitas_de_la_sede_y_registros_del_equipo_exacto(self):
        equipo = EquipoInstalado.objects.create(sede=self.sede_a, sistema="cctv", tipo="Cámara portería")
        fecha = timezone.now() - timedelta(days=2)
        anterior = ActaSoporte.objects.create(
            numero=910001, empresa=self.emp_a, sede=self.sede_a, ticket=self.ticket,
            fecha=fecha, resultado=ActaSoporte.Resultado.PARCIAL, observaciones="Pendiente de probar la cámara.",
        )
        EquipoActa.objects.create(acta=anterior, equipo_instalado=equipo, equipo="Cámara portería",
                                  observaciones="Imagen intermitente en portería.")
        EquipoActa.objects.create(acta=anterior, clase=EquipoActa.Clase.REQUERIDO, equipo="Fuente de repuesto")
        ActaSoporte.objects.create(numero=910002, empresa=self.emp_a, fecha=fecha,
                                   observaciones="Hallazgo de una sede sin asignar.")
        self.client.force_login(self.agente)
        respuesta = self.client.get(reverse("acta_nueva", args=[self.ticket.radicado]))
        self.assertContains(respuesta, "Pendiente de probar la cámara.")
        self.assertContains(respuesta, "Fuente de repuesto")
        self.assertContains(respuesta, "Imagen intermitente en portería.")
        self.assertContains(respuesta, "Acta 910001")
        self.assertNotContains(respuesta, "Hallazgo de una sede sin asignar.")
