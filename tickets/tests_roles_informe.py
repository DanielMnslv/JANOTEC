"""14/12/2026: Jorge (encargado del cronograma y de los informes) redacta el informe y lo pasa al Coordinador TIC; el
Coordinador lo revisa y lo envía a dirección, se lo devuelve o, si dirección está ocupada, lo entrega como urgente."""
from django.core import mail
from django.urls import reverse

from accounts.models import Usuario

from . import mi_dia
from .models import Ticket
from .tests import BaseTickets

E = Ticket.Estado
DATOS = {"destinatario": "Empresa A", "asunto": "Desmonte", "introduccion": "Texto", "actividades": "Una",
         "justificacion": "", "conclusiones": "Listo", "recomendaciones": ""}


class EncargadoInformesTests(BaseTickets):
    def setUp(self):
        super().setUp()
        from django.utils import timezone

        from .models import ActaSoporte
        self.direccion = Usuario.objects.create_user("miguel", "dir@x.co", "Clave-segura-1", rol="direccion")
        self.ticket = self.crear_ticket(sede=self.sede_a, estado=E.INFORME, asignado_a=self.agente)
        ActaSoporte.objects.create(numero=100900, fecha=timezone.now(), empresa=self.emp_a, sede=self.sede_a,
                                   tecnico=self.agente, actividad="Mantenimiento", sistema="CCTV",
                                   diagnostico="Se limpiaron las cámaras.", resultado="solucionado", ticket=self.ticket,
                                   origen=ActaSoporte.Origen.PLATAFORMA)
        self.url = reverse("informe_borrador", args=[self.ticket.radicado])
        self.jorge = Usuario.objects.create_user("jespinosa", "j.espinosa@x.co", "Clave-segura-1", rol="agente",
                                                 first_name="Jorge", last_name="Espinosa", lleva_cronograma=True)
        self.daniel = Usuario.objects.create_user("djimenez", "d.jimenez@x.co", "Clave-segura-1", rol="agente",
                                                  first_name="Daniel", tambien_coordinador=True, tambien_tecnico=True)
        Usuario.objects.filter(pk=self.supervisor.pk).update(is_active=False)  # el Coordinador TIC es Daniel

    def test_permisos_del_encargado(self):
        self.assertTrue(self.jorge.es_supervisor)       # arma el cronograma y ve el área técnica
        self.assertFalse(self.jorge.es_coordinador)
        self.assertFalse(self.jorge.revisa_informes)    # no envía a dirección
        self.assertTrue(self.daniel.revisa_informes)
        self.assertEqual(list(Usuario.revisores_informes()), [self.daniel])
        self.assertEqual(set(Usuario.encargados_cronograma()), {self.jorge, self.daniel})
        self.client.force_login(self.jorge)
        self.assertEqual(self.client.get(reverse("cronograma:semana")).status_code, 200)

    def test_jorge_redacta_daniel_revisa_y_envia(self):
        self.client.force_login(self.jorge)
        self.client.post(self.url, {"accion": "generar"})
        b = self.ticket.informes_borrador.get()
        pagina = self.client.get(self.url)
        self.assertContains(pagina, "Pasar a revisión del Coordinador TIC")
        self.assertNotContains(pagina, 'value="enviar"')
        self.assertEqual(self.client.post(self.url, {**DATOS, "accion": "enviar"}).status_code, 403)
        mail.outbox.clear()
        self.client.post(self.url, {**DATOS, "accion": "listo"})
        b.refresh_from_db()
        self.assertTrue(b.listo_para_revisar)
        self.assertEqual(b.listo_por, self.jorge)
        self.assertEqual([m.to for m in mail.outbox], [["d.jimenez@x.co"]])
        self.assertIn("para revisar", mail.outbox[0].subject)
        # Jorge no puede entregarlo como urgente
        self.client.post(reverse("entregar_informe", args=[self.ticket.radicado]),
                         {"nota": "x", "destino": "cliente", "urgente": "1", "motivo_urgencia": "Dirección ocupada hoy"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.estado, E.INFORME)

        # Daniel lo ve en sus pendientes y lo envía a dirección
        items = next(g for g in mi_dia.coordinacion(self.daniel) if g["clave"] == "informes")["items"]
        self.assertIn("Jorge Espinosa lo pasó a revisión", items[0]["detalle"])
        self.client.force_login(self.daniel)
        self.assertContains(self.client.get(self.url), "Devolver a quien lo redactó")
        mail.outbox.clear()
        self.client.post(self.url, {**DATOS, "accion": "enviar"})
        b.refresh_from_db()
        self.assertTrue(b.en_revision)
        self.assertIsNone(b.listo_en)
        self.assertEqual([m.to for m in mail.outbox], [["dir@x.co"]])

    def test_daniel_devuelve_a_jorge(self):
        self.client.force_login(self.jorge)
        self.client.post(self.url, {"accion": "generar"})
        self.client.post(self.url, {**DATOS, "accion": "listo"})
        self.client.force_login(self.daniel)
        mail.outbox.clear()
        self.client.post(self.url, {"accion": "devolver_autor", "motivo_autor": "Falta la foto del rack"})
        b = self.ticket.informes_borrador.get()
        self.assertFalse(b.listo_para_revisar)
        self.assertEqual([m.to for m in mail.outbox], [["j.espinosa@x.co"]])
        self.assertIn("Falta la foto del rack", mail.outbox[0].body)
        items = next(g for g in mi_dia.coordinacion(self.jorge) if g["clave"] == "informes")["items"]
        self.assertIn("devolvieron", items[0]["detalle"])
        # Jorge no ve «Por recepcionar» ni las salidas de material: solo cronograma e informes
        claves = [g["clave"] for g in mi_dia.coordinacion(self.jorge)]
        self.assertNotIn("recepcionar", claves)
        self.assertNotIn("salidas", claves)

    def test_daniel_entrega_urgente_si_direccion_esta_ocupada(self):
        self.client.force_login(self.jorge)
        self.client.post(self.url, {"accion": "generar"})
        self.client.post(self.url, {**DATOS, "accion": "listo"})
        self.client.force_login(self.daniel)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("entregar_informe", args=[self.ticket.radicado]),
                             {"nota": "Conclusiones", "destino": "cliente", "urgente": "1",
                              "motivo_urgencia": "Dirección está muy ocupada esta semana"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.estado, E.VISITA_EJECUTADA)
        self.assertTrue(any("sin su aprobación" in m.subject for m in mail.outbox))


class MigracionJorgeTests(BaseTickets):
    def test_jorge_queda_encargado_y_deja_de_ser_coordinador(self):
        import importlib

        from django.apps import apps
        mig = importlib.import_module("accounts.migrations.0027_lleva_cronograma")
        jorge = Usuario.objects.create_user("jespinosa", "j.espinosa@x.co", "Clave-segura-1", rol="supervisor",
                                            first_name="Jorge")
        mig.asignar(apps, None)
        jorge.refresh_from_db()
        self.assertTrue(jorge.lleva_cronograma)
        self.assertEqual(jorge.rol, "agente")
        self.assertFalse(jorge.is_staff)
        self.assertTrue(jorge.es_supervisor)
        self.assertFalse(jorge.revisa_informes)


class ReabrirParaInformeTests(BaseTickets):
    def test_cerrado_con_acta_se_reabre_en_informe(self):
        from django.utils import timezone

        from .models import ActaSoporte
        ticket = self.crear_ticket(sede=self.sede_a, estado=E.CERRADO, asignado_a=self.agente)
        ActaSoporte.objects.create(numero=100901, fecha=timezone.now(), empresa=self.emp_a, sede=self.sede_a,
                                   tecnico=self.agente, actividad="Desinstalación", sistema="CCTV",
                                   diagnostico="Se desmontaron las cámaras.", resultado="solucionado", ticket=ticket,
                                   origen=ActaSoporte.Origen.PLATAFORMA)
        self.client.force_login(self.supervisor)
        self.client.post(reverse("gestionar", args=[ticket.radicado]),
                         {"visibilidad": "interno", "mensaje": "Se reabre para elaborar el informe de desmonte.",
                          "estado": E.INFORME, "prioridad": ticket.prioridad, "asignado_a": self.agente.pk})
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, E.INFORME)
        self.assertContains(self.client.get(reverse("ticket_detalle", args=[ticket.radicado])), "informe")


class ActaSinMarcarTests(BaseTickets):
    def test_acta_guardada_sin_marcar_ofrece_marcar_la_visita(self):
        from django.utils import timezone

        from .models import ActaSoporte
        ticket = self.crear_ticket(sede=self.sede_a, estado=E.EN_CRONOGRAMA, asignado_a=self.agente)
        ActaSoporte.objects.create(numero=100964, fecha=timezone.now(), empresa=self.emp_a, sede=self.sede_a,
                                   tecnico=self.agente, actividad="Soporte", sistema="CCTV", diagnostico="Sin visual.",
                                   resultado="parcial", ticket=ticket, origen=ActaSoporte.Origen.PLATAFORMA)
        self.client.force_login(self.supervisor)
        pagina = self.client.get(reverse("ticket_detalle", args=[ticket.radicado]))
        self.assertContains(pagina, "Ya tiene el acta N° 100964")
        self.client.post(reverse("omitir_paso", args=[ticket.radicado]), {"accion": "visita_ejecutada"})
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, E.PENDIENTE_VISITA)  # parcial: queda pendiente de nueva visita
        self.assertNotContains(self.client.get(reverse("ticket_detalle", args=[ticket.radicado])), "Ya tiene el acta N°")


class InformeDesdePendienteTests(BaseTickets):
    def test_pendiente_de_visita_con_acta_pasa_a_informe(self):
        from django.utils import timezone

        from .models import ActaSoporte
        ticket = self.crear_ticket(sede=self.sede_a, estado=E.PENDIENTE_VISITA, asignado_a=self.agente)
        ActaSoporte.objects.create(numero=100965, fecha=timezone.now(), empresa=self.emp_a, sede=self.sede_a,
                                   tecnico=self.agente, actividad="Soporte", sistema="CCTV", diagnostico="Sin visual.",
                                   resultado="parcial", ticket=ticket, origen=ActaSoporte.Origen.PLATAFORMA)
        self.client.force_login(self.supervisor)
        self.client.post(reverse("gestionar", args=[ticket.radicado]),
                         {"visibilidad": "interno", "mensaje": "Se elabora el informe de la visita parcial.",
                          "estado": E.INFORME, "prioridad": ticket.prioridad, "asignado_a": self.agente.pk})
        ticket.refresh_from_db()
        self.assertEqual(ticket.estado, E.INFORME)
