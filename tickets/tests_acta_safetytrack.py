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


class CredencialesSeguidasTests(BaseTickets):
    """24/12/2026: «Usuario: admin CONTRASEÑA NRV: Janotec3258» y claves pegadas a una IP también se tapan."""

    def test_usuario_y_contrasena_seguidos_y_claves_tras_ip(self):
        from .acta_safetytrack import sin_credenciales
        t = sin_credenciales("Usuario: admin CONTRASEÑA NRV : Janotec3258 Cámaras: código de verificación: Janotec3258 "
                             "Contraseña cámaras: 192.168.0.63 Inparme2023. 192.168.061 Inparme2023.")
        for secreto in ("admin", "Janotec3258", "Inparme2023", "192.168"):
            self.assertNotIn(secreto, t)
        self.assertEqual(sin_credenciales("Cámara bala serial GS9012603, se cambia la clave de acceso"),
                         "Cámara bala serial GS9012603, se cambia la clave de acceso")


class InformeVariasActasTests(BaseTickets):
    def test_oraciones_y_sistemas(self):
        from .informe import oraciones
        o = oraciones("Se realiza limpieza general. Según directivos Se realiza instalación de 2 cámaras tipo bala IP en las "
                      "áreas afectadas A petición del área de sistema se requiere un disco duro de 4 TB. De carácter urgente "
                      "para realizar backups de grabador.")
        self.assertEqual(o[1], "Según directivos, se realiza instalación de 2 cámaras tipo bala IP en las áreas afectadas")
        self.assertTrue(o[2].startswith("A petición del área de sistema se requiere un disco duro de 4 TB de carácter urgente"))


class RevisionActaTests(BaseTickets):
    """26/12/2026: el acta importada se revisa: contradicciones (reglas) y redacción (IA, sin cambiar datos)."""

    def _acta(self):
        from django.utils import timezone

        from .models import ActaSoporte, EquipoActa
        ticket = self.crear_ticket(sede=self.sede_a, estado=Ticket.Estado.EN_CRONOGRAMA, asignado_a=self.agente)
        acta = ActaSoporte.objects.create(numero=43000, ticket=ticket, empresa=ticket.empresa, fecha=timezone.now(),
                                          resultado="solucionado", diagnostico="alarma con bajo nivel de bateria",
                                          observaciones="Se realiza mantenimiento y cambio de pilas doble AA a sensores.")
        EquipoActa.objects.create(acta=acta, clase=EquipoActa.Clase.UTILIZADO, equipo="Balun", cantidad="2",
                                  observaciones="Se realiza reemplazo de 3 pares de balun y 3 adaptadores")
        EquipoActa.objects.create(acta=acta, clase=EquipoActa.Clase.UTILIZADO, equipo="Pilas AAA", cantidad="3",
                                  observaciones="Reemplazo de pilas sensor PIR zona 1")
        EquipoActa.objects.create(acta=acta, clase=EquipoActa.Clase.UTILIZADO, equipo="Cambio de pilas AAA", cantidad="6",
                                  observaciones="6 pilas AAA para sensor PIR comedor")
        return acta

    def test_reglas_encuentran_las_contradicciones(self):
        from .revision_acta import alertas_reglas
        textos = [a["texto"] for a in alertas_reglas(self._acta())]
        self.assertTrue(any("Balun" in t and "3 pares de balun" in t for t in textos), textos)
        self.assertTrue(any("pilas AAA" in t and "pilas AA" in t for t in textos), textos)
        self.assertFalse(any("Cambio de pilas AAA" in t and "cantidad" in t for t in textos), textos)

    def test_ia_corrige_sin_cambiar_numeros_y_se_puede_restaurar(self):
        from unittest import mock

        from . import revision_acta
        acta = self._acta()
        equipos = list(acta.equipos.order_by("id"))
        datos = {"diagnostico": "Alarma con bajo nivel de batería.",
                 "observaciones": "Se realiza mantenimiento y cambio de pilas doble AA en los sensores.",
                 "equipos": [{"i": 1, "equipo": "Balun", "observaciones": "Se reemplazan 2 pares de balun"},  # cambia un número
                             {"i": 2, "equipo": "Pilas AAA", "observaciones": "Reemplazo de pilas del sensor PIR, zona 1."}],
                 "alertas": [{"equipo": None, "texto": "¿Las pilas son AA o AAA?"}]}
        with mock.patch.object(revision_acta, "_pedir_ia", return_value=datos):
            r = revision_acta.revisar(acta)
        acta.refresh_from_db()
        self.assertEqual(acta.diagnostico, "Alarma con bajo nivel de batería.")
        equipos[0].refresh_from_db()
        self.assertIn("3 pares", equipos[0].observaciones)  # la IA cambió el 3 por 2: se deja como lo escribió el técnico
        equipos[1].refresh_from_db()
        self.assertEqual(equipos[1].observaciones, "Reemplazo de pilas del sensor PIR, zona 1.")
        self.assertEqual(r["estado"], "pendiente")
        self.assertTrue(r["alertas"])
        self.client.force_login(self.supervisor)
        pagina = self.client.get(reverse("acta_detalle", args=[acta.numero]))
        self.assertContains(pagina, "Revisión del acta")
        self.assertContains(pagina, "Guardar corrección")
        # corregir la cantidad del balun desde la revisión
        self.client.post(reverse("acta_revision", args=[acta.numero]),
                         {"accion": "equipo", "equipo": equipos[0].pk, "nombre": "Balun", "cantidad": "3",
                          "observaciones": equipos[0].observaciones})
        equipos[0].refresh_from_db()
        self.assertEqual(equipos[0].cantidad, "3")
        self.client.post(reverse("acta_revision", args=[acta.numero]), {"accion": "restaurar"})
        acta.refresh_from_db()
        self.assertEqual(acta.diagnostico, "alarma con bajo nivel de bateria")
