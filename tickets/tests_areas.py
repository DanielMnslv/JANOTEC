"""10/12/2026: el menú lateral lleva «Mi día» y una opción por área; cada área muestra sus opciones en tarjetas."""
from django.test import TestCase
from django.urls import reverse

from accounts.models import Usuario


class AreasEnTarjetasTests(TestCase):
    def setUp(self):
        self.coord = Usuario.objects.create_user("coord", "c@j.test", "Clave-segura-1", rol="supervisor")
        self.fin = Usuario.objects.create_user("fin", "f@j.test", "Clave-segura-1", rol="financiera")

    def test_menu_solo_areas_y_tarjetas_con_pasos(self):
        self.client.force_login(self.coord)
        html = self.client.get(reverse("mi_dia")).content.decode()
        menu = html.split('class="barra-menu"', 1)[1].split("</nav>", 1)[0]
        self.assertIn(reverse("area", args=["tecnica"]), menu)
        self.assertNotIn(reverse("cronograma:semana"), menu)  # las opciones ya no van en el menú
        r = self.client.get(reverse("area", args=["tecnica"]))
        self.assertEqual(r.status_code, 200)
        pasos = r.context["secciones"][0]
        self.assertTrue(pasos["pasos"])
        self.assertEqual([t.paso for t in pasos["tarjetas"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual(pasos["tarjetas"][0].nombre, "Recepcionar")
        self.assertContains(r, "Cronograma")
        self.assertContains(r, "tarjeta-area-paso")
        # Desde una página del área se ve el enlace para volver a sus tarjetas
        self.assertContains(self.client.get(reverse("cronograma:semana")), 'class="migas-area')

    def test_area_ajena_no_existe(self):
        self.client.force_login(self.fin)
        self.assertEqual(self.client.get(reverse("area", args=["tecnica"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("area", args=["financiera"])).status_code, 200)



from .tests_mi_dia import Base as BaseMiDia  # noqa: E402


class PendientesEnElAreaTests(BaseMiDia):
    """10/12/2026: sin «Mi día» en el menú, sus pendientes salen al final de la página de cada área."""

    def test_coordinacion_ve_por_recepcionar_en_area_tecnica(self):
        t = self.ticket()
        self.client.force_login(self.coord)
        r = self.client.get(reverse("area", args=["tecnica"]))
        self.assertNotContains(r, t.radicado)  # 10/12/2026: sin lista larga; «Por recepcionar» ya es la tarjeta 1
        self.assertGreaterEqual(r.context["total"], 1)
        # Lo que no tiene tarjeta propia (p. ej. visitas pasadas sin acta) sale como tarjeta con su lista aparte
        from datetime import timedelta

        from django.utils import timezone

        from cronograma.models import Actividad

        t2 = self.ticket(estado="en_cronograma")
        Actividad.objects.create(ticket=t2, fecha=timezone.localdate() - timedelta(days=3), hora_inicio="08:00",
                                 hora_fin="12:00", cliente="X", actividad="x")
        r = self.client.get(reverse("area", args=["tecnica"]))
        tarjeta = next(t for s in r.context["secciones"] for t in s["tarjetas"] if getattr(t, "get", None) and t["nombre"] == "Visitas pasadas sin acta")
        self.assertEqual(tarjeta["contador"], 1)
        lista = self.client.get(tarjeta["url"])
        self.assertContains(lista, t2.radicado)
        self.assertContains(lista, 'class="migas-area')
