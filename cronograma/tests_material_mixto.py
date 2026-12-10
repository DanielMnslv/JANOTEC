"""10/12/2026: editar una visita cuyo material mezcla ítems del inventario ([CÓDIGO]) y escritos a mano daba error 500."""
from django.urls import reverse

from inventario.models import Insumo

from .models import Actividad
from .tests import BaseCronograma, proximo


class MaterialMixtoTests(BaseCronograma):
    def test_editar_con_material_del_inventario_y_escrito_a_mano(self):
        Insumo.objects.create(codigo="CAJ-SOB-PLA", descripcion="Caja de sobreponer Plastica")
        dia = proximo(1)
        insumos = "50cm de varilla de cobre\r\nanillo para varilla\r\n1 Caja de sobreponer Plastica [CAJ-SOB-PLA]"
        self.programar(dia, insumos=insumos)
        a = Actividad.objects.get()
        datos = {"ticket": self.ticket.pk, "fecha": dia.isoformat(), "hora_inicio": "08:00", "hora_fin": "17:00",
                 "cliente": "Grupo del Llano", "sede": "Manare", "actividad": "x", "tipo": "mantenimiento",
                 "linea": "CCTV", "encargados": [self.tec.pk], "notificar_a": "fernando@llano.co",
                 "sst_duracion": "medio día", "insumos": insumos}
        r = self.client.post(reverse("cronograma:editar", args=[a.pk]), datos)
        self.assertEqual(r.status_code, 302)
        datos["insumos"] = insumos + "\r\n15 metros de cable numero 10"
        r = self.client.post(reverse("cronograma:editar", args=[a.pk]), datos)
        self.assertEqual(r.status_code, 302)
        a.refresh_from_db()
        self.assertIn("cable numero 10", a.insumos)
