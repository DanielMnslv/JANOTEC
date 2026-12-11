"""11/12/2026: rol SST y SIG (Pedro Martínez). Ve los acompañamientos HSE y sus documentos; cuando la visita lo lleva,
su identificación y seguridad social van con la autorización de ingreso, igual que las de los técnicos."""
from django.core import mail
from django.urls import reverse

from accounts.models import Usuario
from tickets.models import Ticket

from . import servicios
from .models import Actividad
from .tests import BaseCronograma, proximo


class RolSstTests(BaseCronograma):
    def setUp(self):
        super().setUp()
        self.pedro = Usuario.objects.create_user("pmartinez", "p.martinez@seguridadjano.test", "Clave-segura-1",
                                                 rol="sst", first_name="Pedro Andrés", last_name="Martínez Amado",
                                                 cargo="Analista SIG encargado SST")

    def test_permisos_del_rol(self):
        p = self.pedro
        self.assertTrue(p.es_sst and p.es_interno and p.ve_acompanamientos_sst)
        self.assertFalse(p.es_personal or p.es_supervisor or p.is_staff or p.radica_para_clientes)
        self.assertEqual(p.rol_corto, "SST y SIG")
        self.assertNotIn(p, Usuario.tecnicos())  # no sale en la lista de técnicos de una visita
        self.assertIn(p, Usuario.con_documentos())

    def test_entra_a_sus_acompanamientos_y_documentos_y_no_al_cronograma(self):
        self.client.force_login(self.pedro)
        r = self.client.get(reverse("inicio"), follow=True)
        self.assertEqual(r.resolver_match.url_name, "acompanamientos_sst")
        self.assertContains(r, "Mis documentos")
        self.assertEqual(self.client.get(reverse("cronograma:mis_documentos")).status_code, 200)
        self.assertEqual(self.client.get(reverse("cronograma:documentos_tecnico", args=[self.tec.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("cronograma:semana")).status_code, 403)
        self.assertEqual(self.client.get(reverse("cronograma:documentos")).status_code, 403)
        self.client.force_login(self.cli)
        self.assertEqual(self.client.get(reverse("cronograma:acompanamientos_sst")).status_code, 403)

    def test_sube_su_seguridad_social(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.pedro)
        archivo = SimpleUploadedFile("aportes.pdf", b"%PDF-1.4 x", content_type="application/pdf")
        self.client.post(reverse("cronograma:mis_documentos"),
                         {"tipo": "seguridad_social", "archivo": archivo, "vigente_hasta": "2026-12-31"})
        doc = self.pedro.documentos.get()
        self.assertEqual((doc.tipo, doc.actual, doc.subido_por), ("seguridad_social", True, self.pedro))
        self.assertEqual(self.client.get(reverse("cronograma:documento", args=[doc.pk])).status_code, 200)

    def test_el_coordinador_lo_ve_en_documentos_del_personal(self):
        self.client.force_login(self.coord)
        r = self.client.get(reverse("cronograma:documentos"))
        self.assertIn(self.pedro, [f["tecnico"] for f in r.context["filas"]])

    def otro_ticket(self, asunto):
        return Ticket.objects.create(empresa=self.emp, solicitante=self.cli, categoria=self.cat, asunto=asunto,
                                     descripcion=asunto, contacto_email="a@llano.co", estado=Ticket.Estado.RECEPCIONADO)

    def test_lista_de_acompanamientos(self):
        self.programar(proximo(1), sst="on", sst_persona="Pedro", sst_trabajo="alturas")
        self.programar(proximo(2), ticket=self.otro_ticket("sin sst"))  # sin SST: no sale
        self.client.force_login(self.pedro)
        r = self.client.get(reverse("cronograma:acompanamientos_sst"))
        self.assertEqual(len(r.context["filas"]), 1)
        self.assertEqual(r.context["filas"][0]["acompanante"], self.pedro)
        self.programar(proximo(3), ticket=self.otro_ticket("otra"), sst="on", sst_persona="Javier Ruiz")  # otra persona HSE
        self.client.force_login(self.pedro)
        self.assertEqual(len(self.client.get(reverse("cronograma:acompanamientos_sst")).context["filas"]), 1)
        self.assertEqual(len(self.client.get(reverse("cronograma:acompanamientos_sst") + "?todas=1").context["filas"]), 2)

    def test_quien_acompana(self):
        self.programar(proximo(1), sst="on", sst_persona="pedro martinez")
        a = Actividad.objects.get()
        self.assertEqual(a.acompanante_sst(), self.pedro)  # sin tildes ni mayúsculas
        for persona, esperado in (("", self.pedro), ("Javier", None), ("Martínez", self.pedro)):
            a.sst_persona = persona
            self.assertEqual(a.acompanante_sst(), esperado, persona)
        a.sst = False
        self.assertIsNone(a.acompanante_sst())
        a.sst, a.sst_persona = True, ""
        Usuario.objects.create_user("otra", "otra@janotec.test", "Clave-segura-1", rol="sst", first_name="Laura")
        self.assertIsNone(a.acompanante_sst())  # dos de SST y nadie escrito: no se adivina

    def test_sus_documentos_van_en_la_autorizacion(self):
        self.con_documentos(self.tec, self.pedro)
        self.programar(proximo(1), sst="on", sst_persona="Pedro")
        a = Actividad.objects.get()
        adjuntos, problemas = servicios.documentos_para(a)
        self.assertEqual(problemas, [])
        self.assertEqual({d.usuario for d in adjuntos}, {self.tec, self.pedro})
        mail.outbox.clear()
        servicios.enviar_autorizacion(a, self.coord)
        correo = next(m for m in mail.outbox if "Autorización de ingreso" in m.subject)
        self.assertEqual(len(correo.attachments), 4)
        self.assertIn("Acompañamiento SST: Pedro Andrés Martínez Amado", correo.body)

    def test_sin_sst_o_sin_documentos(self):
        self.con_documentos(self.tec)
        self.programar(proximo(1))
        adjuntos, problemas = servicios.documentos_para(Actividad.objects.get())
        self.assertEqual(({d.usuario for d in adjuntos}, problemas), ({self.tec}, []))
        Actividad.objects.update(sst=True, sst_persona="Pedro")
        _, problemas = servicios.documentos_para(Actividad.objects.get())
        self.assertEqual(len(problemas), 2)  # avisa que a Pedro le faltan los suyos
        self.assertTrue(all(p.startswith("Pedro Andrés Martínez Amado: falta") for p in problemas))
