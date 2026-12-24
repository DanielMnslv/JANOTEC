"""23/12/2026: el PDF de un acta de SafetyTrack se convierte en el acta de la plataforma."""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from .acta_safetytrack import leer
from .models import ActaSoporte, Ticket
from .tests import BaseTickets

LINEAS = ["FORMULARIO No.43003 - ACTA SOPORTE V1", "USUARIO GESTOR:", "ESPINOSA CALDERON JORGE", "ALBERTO",
          "FECHA ELABORACIÓN:", "2026-12-18 18:07:45", "Acta de Soporte, Instalación, Desinstalación", "Ciudad", "Cabuyaro",
          "Cliente", "Empresa A", "Sede", "SEDE PRUEBA 1", "Actividad realizada", "Soporte", "Instalación",
          "Mantenimiento del sistema de:", "CCTV", "Diagnóstico", "Sistema de alarma sin conexión.", "Relación de equipos",
          "Equipos", "DVR", "Marca del equipo", "Hik-visión", "Serial del equipo", "732020859", "Cantidad", "1",
          "Observaciones del equipo", "Se realiza la configuración del sistema.", "Foto del equipo", "Equipos",
          "Batería 12 V", "Marca del equipo", "POWERT", "Serial del equipo", "No aplica", "Cantidad", "1",
          "Observaciones del equipo", "Se realiza reemplazo de batería.", "Foto del equipo", "Resultado del mantenimiento",
          "Solucionado", "Observaciones del resultado del soporte", "Quedó funcionando.", "Asistentes",
          "Apellidos y nombres del técnico", "Alberto Espinosa", "Cargo", "Analista", "Firma del técnico",
          "Apellidos y nombres representante del cliente", "Oscar Salamanca", "Cargo representante del cliente",
          "Director administrativo", "Firma Representante del cliente", "Copia correo a", "a@x.co ; b@x.co"]


def pdf():
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = 760
    for linea in LINEAS:
        c.drawString(40, y, linea)
        y -= 13
        if y < 50:
            c.showPage()
            y = 760
    c.save()
    return SimpleUploadedFile("ACTA_SOPORTE_V1-43003.pdf", buf.getvalue(), content_type="application/pdf")


class ActaSafetyTrackTests(BaseTickets):
    def test_lee_el_acta(self):
        d = leer(pdf())
        self.assertEqual(d["numero"], 43003)
        self.assertEqual(d["resultado"], "solucionado")
        self.assertEqual([e["equipo"] for e in d["equipos"]], ["DVR", "Batería 12 V"])
        self.assertEqual(d["equipos"][1]["serial"], "")
        self.assertEqual(d["recibio"], "Oscar Salamanca")

    def test_se_crea_el_acta_en_el_ticket(self):
        ticket = self.crear_ticket(sede=self.sede_a, estado=Ticket.Estado.EN_CRONOGRAMA, asignado_a=self.agente)
        self.client.force_login(self.supervisor)
        self.client.post(reverse("vincular_acta", args=[ticket.radicado]), {"pdf_safetytrack": pdf()})
        acta = ActaSoporte.objects.get(numero=43003)
        self.assertEqual(acta.ticket, ticket)
        self.assertEqual(acta.origen, ActaSoporte.Origen.SAFETYTRACK)
        self.assertEqual(acta.equipos.count(), 2)
        self.assertEqual(acta.equipos.get(equipo="Batería 12 V").clase, "utilizado")
        self.assertTrue(acta.pdf_original)
        # el paso a paso ofrece marcar la visita como ejecutada con esta acta
        self.assertContains(self.client.get(reverse("ticket_detalle", args=[ticket.radicado])), "Ya tiene el acta N° 43003")


class CredencialesTests(BaseTickets):
    def test_no_se_guardan_contrasenas_ni_ip(self):
        from .acta_safetytrack import sin_credenciales
        self.assertEqual(sin_credenciales("Contraseña NVR Jano2023."), "Contraseña NVR [reservada].")
        self.assertEqual(sin_credenciales("Dispositivo IP 192.168.1.21 Contraseña Janotec2006 visual"),
                         "Dispositivo IP [reservada] Contraseña [reservada] visual")
        self.assertEqual(sin_credenciales("Se realizó la limpieza de la cámara."), "Se realizó la limpieza de la cámara.")


class ReservadosTests(BaseTickets):
    """24/12/2026: las contraseñas e IP quedan completas para el personal de JANOTEC; el cliente ve «[reservada]»."""

    def test_acta_real_con_credenciales(self):
        import os

        ruta = "/mnt/user-data/uploads/f8346bd7-ACTA_SOPORTE_V1-43115_1.pdf"
        if not os.path.exists(ruta):
            self.skipTest("sin el PDF de ejemplo")
        from .acta_safetytrack import crear
        from .models import DatoReservado

        ticket = self.crear_ticket(sede=self.sede_a, estado=Ticket.Estado.EN_CRONOGRAMA, asignado_a=self.agente)
        with open(ruta, "rb") as f:
            acta, avisos = crear(ticket, SimpleUploadedFile("a.pdf", f.read()), self.supervisor)
        self.assertTrue(any("Credenciales y datos de red" in a for a in avisos))
        fotos = DatoReservado.objects.filter(acta=acta).exclude(archivo="")
        self.assertTrue(fotos.exists())
        self.assertFalse(acta.equipos.first().fotos.exists())
        url = reverse("acta_detalle", args=[acta.numero])
        self.client.force_login(self.supervisor)
        self.assertContains(self.client.get(url), "Credenciales y datos de red")
        foto = reverse("archivo_acta", args=["reservado", fotos.first().pk])
        self.assertEqual(self.client.get(foto).status_code, 200)
        self.client.force_login(self.cli_a)
        r = self.client.get(url)
        if r.status_code == 200:
            self.assertNotContains(r, "Credenciales y datos de red")
        self.assertEqual(self.client.get(foto).status_code, 404)
