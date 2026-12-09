"""Alerta de propuestas con una semana sin respuesta del cliente (comercial/sin_respuesta.py, 09/12/2026)."""
from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Empresa, Sede, Usuario
from comercial import sin_respuesta
from comercial.models import FichaComercial, PropuestaVersion
from tickets.models import Categoria, Ticket


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", CORREO_CLIENTES_PRUEBA="")
class PropuestasSinRespuestaTests(TestCase):
    def setUp(self):
        self.tatiana = Usuario.objects.create_user("smedina", "c.medina@seguridadjano.com", "Clave-segura-1",
                                                   rol="administrativo", sigue_propuestas=True)
        self.otro = Usuario.objects.create_user("otro", "otro@janotec.test", "Clave-segura-1", rol="administrativo")
        empresa = Empresa.objects.create(razon_social="Gases del Llano", nit="800")
        sede = Sede.objects.create(empresa=empresa, nombre="Caños Negros")
        cat = Categoria.objects.create(nombre="CCTV")
        self.n = 0

        def propuesta(dias, etapa=FichaComercial.Etapa.ENVIADA, estado=PropuestaVersion.Estado.ENVIADA):
            t = Ticket.objects.create(empresa=empresa, sede=sede, solicitante=self.otro, categoria=cat, tipo="cotizacion",
                                      asunto="Ampliación de cámaras", descripcion="x")
            ficha = FichaComercial.objects.create(ticket=t, etapa=etapa)
            return PropuestaVersion.objects.create(ficha=ficha, numero=1, codigo=f"PE-{t.pk}", estado=estado,
                                                   enviada=timezone.now() - timedelta(days=dias))
        self.vieja = propuesta(8)
        self.reciente = propuesta(3)
        propuesta(10, estado=PropuestaVersion.Estado.APROBADA, etapa=FichaComercial.Etapa.APROBADA)

    def test_solo_las_de_una_semana_sin_respuesta(self):
        self.assertEqual([v for v, _d in sin_respuesta.pendientes()], [self.vieja])

    def test_correo_a_tatiana_una_vez_por_semana(self):
        sin_respuesta.avisar()
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["c.medina@seguridadjano.com"])
        self.assertIn("URGENTE", m.subject)
        self.assertIn(self.vieja.ficha.ticket.radicado, m.body)
        sin_respuesta.avisar()
        self.assertEqual(len(mail.outbox), 1, "no se repite el mismo día")
        sin_respuesta.avisar(timezone.now() + timedelta(days=7))
        self.assertEqual(len(mail.outbox), 2, "se repite a la semana si sigue sin respuesta")

    def test_aviso_grande_en_la_plataforma(self):
        self.client.force_login(self.tatiana)
        r = self.client.get(reverse("mi_dia"))
        self.assertContains(r, "alerta-propuestas")
        self.assertContains(r, "sin respuesta del cliente hace más de una semana")
        self.client.force_login(self.otro)
        self.assertNotContains(self.client.get(reverse("mi_dia")), "alerta-propuestas")
