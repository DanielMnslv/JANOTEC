"""23/12/2026: lo que pide la central de monitoreo (lidercentral@seguridadjano.com) llega como aviso por revisar."""
from accounts.models import Empresa, Sede

from . import procesar as p
from .tests import Base, correo

TEXTO = ("Buenas tardes,\n\nPor medio del presente se pone en conocimiento la novedad presentada con el sistema de alarma "
         "de Llanogas Chipaque: el transformador no está suministrando energía al panel.\n\nSe solicita de manera urgente "
         "la programación de una visita técnica.")


class CentralSolicitudTests(Base):
    def setUp(self):
        super().setUp()
        self.llanogas = Empresa.objects.create(razon_social="GASES DEL LLANO S.A. E.S.P. LLANOGAS", nit="9")
        self.chipaque = Sede.objects.create(empresa=self.llanogas, nombre="Chipaque", ciudad="Chipaque")
        Sede.objects.create(empresa=self.llanogas, nombre="Caños Negros", ciudad="Villavicencio")

    def test_la_solicitud_de_la_central_queda_con_la_sede_que_nombra(self):
        r = p.procesar(correo(remitente="Líder Central <lidercentral@seguridadjano.com>",
                              asunto="Solicitud urgente de visita técnica por falla en el sistema de alarma – Llanogas Chipaque",
                              cuerpo=TEXTO))
        self.assertEqual(r.accion, "nuevo")
        self.assertEqual(r.correo.empresa, self.llanogas)
        self.assertIn("sede probable: Chipaque", r.correo.nota)
        self.assertEqual(r.correo.estado, "nuevo")

    def test_el_barrido_diario_y_otros_correos_internos_no_son_avisos(self):
        r = p.procesar(correo(remitente="lidercentral@seguridadjano.com",
                              asunto="Novedades sistemas CCTV – Barrido diario 21/12/2026", cuerpo="Sin novedad."))
        self.assertEqual(r.accion, "ignorado")
        r = p.procesar(correo(remitente="j.agudelo@seguridadjano.com", asunto="Servicio temporada decembrina", cuerpo="Hola"))
        self.assertEqual(r.accion, "ignorado")


class CentralContactoTests(CentralSolicitudTests):
    def test_al_radicar_el_contacto_es_quien_aprueba_no_la_central(self):
        from .views import iniciales_de
        self.llanogas.aprueban_ingreso = "fcurrea@grupoejemplo.co"
        self.llanogas.save()
        r = p.procesar(correo(remitente="lidercentral@seguridadjano.com", asunto="Falla alarma Llanogas Chipaque",
                              cuerpo=TEXTO + "\n\nLíder central\n310 111 2233"))
        ini = iniciales_de(r.correo)
        self.assertEqual(ini["contacto_email"], "fcurrea@grupoejemplo.co")
        self.assertNotIn("contacto_telefono", ini)
        self.assertTrue(ini["descripcion"].startswith("Reportado por la central de monitoreo"))
