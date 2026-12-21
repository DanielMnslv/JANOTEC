"""19/12/2026: un informe hecho por fuera se compara con el de la plataforma y queda como ejemplo por revisar."""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from .aprender_informe import comparar, resumen, secciones
from .models import ActaSoporte, EjemploRedaccion, Ticket
from .tests import BaseTickets

LINEAS = ["INFORME DE REQUERIMIENTOS TÉCNICOS", "1. INTRODUCCIÓN", "En atención a la solicitud se presenta el informe.",
          "2. ACTIVIDADES REALIZADAS", "Recorrido por las sedes y revisión del respaldo eléctrico de cada una.",
          "3. DIAGNÓSTICO POR SEDE", "Sede norte: la UPS está alarmada y conectada en cascada a la UPS corporativa.",
          "Sede sur: el NVR y las cámaras están conectados directo a la red, sin respaldo.",
          "4. RESUMEN DE HALLAZGOS Y ACCIONES POR SEDE", "Norte: reemplazar la UPS. Sur: instalar UPS dedicada.",
          "5. CONCLUSIONES", "Ninguna sede tiene respaldo propio y operativo para el sistema CCTV.",
          "6. RECOMENDACIONES Y PENDIENTES", "Medir la carga de cada sede para dimensionar las UPS."] * 2


def pdf(lineas):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = 750
    for linea in lineas:
        c.drawString(40, y, linea)
        y -= 16
        if y < 60:
            c.showPage()
            y = 750
    c.save()
    return buf.getvalue()


class CompararTests(BaseTickets):
    def test_detecta_las_secciones_nuevas(self):
        plataforma = "Introducción:\nTexto\n\nActividades realizadas:\nRecorrido\n\nConclusiones:\nBien"
        subido = "\n".join(LINEAS)
        self.assertIn("3 DIAGNÓSTICO POR SEDE", secciones(subido))
        dif = comparar(plataforma, subido)
        self.assertIn("Diagnóstico por sede", dif["secciones_nuevas"])
        self.assertNotIn("Conclusiones", dif["secciones_nuevas"])
        self.assertIn("secciones que el de la plataforma no tenía", resumen(dif))

    def test_al_entregar_un_informe_propio_queda_como_ejemplo_por_revisar(self):
        ticket = self.crear_ticket(sede=self.sede_a, estado=Ticket.Estado.INFORME, asignado_a=self.agente)
        ActaSoporte.objects.create(numero=100950, fecha=timezone.now(), empresa=self.emp_a, sede=self.sede_a,
                                   tecnico=self.agente, actividad="Soporte", sistema="CCTV", diagnostico="Recorrido.",
                                   resultado="recomendaciones", ticket=ticket, origen=ActaSoporte.Origen.PLATAFORMA)
        self.client.force_login(self.supervisor)
        archivo = SimpleUploadedFile("Informe_propio.pdf", pdf(LINEAS), content_type="application/pdf")
        Usuario = type(self.supervisor)
        Usuario.objects.filter(pk=self.supervisor.pk).update(rol="direccion")  # entrega sin borrador aprobado
        r = self.client.post(reverse("entregar_informe", args=[ticket.radicado]),
                             {"nota": "Ver informe", "destino": "cliente", "informe": archivo}, follow=True)
        e = EjemploRedaccion.objects.get(titulo=f"Informe subido · {ticket.radicado}")
        self.assertFalse(e.activo)
        self.assertEqual(e.origen, EjemploRedaccion.Origen.CORRECCION)
        self.assertIn("DIAGNÓSTICO POR SEDE", e.mejorado)
        self.assertContains(r, "comparó su informe")
        self.assertTrue(ticket.seguimientos.filter(mensaje__startswith="La plataforma comparó").exists())

    def test_un_archivo_ilegible_no_frena_la_entrega(self):
        ticket = self.crear_ticket(sede=self.sede_a, estado=Ticket.Estado.INFORME, asignado_a=self.agente)
        type(self.supervisor).objects.filter(pk=self.supervisor.pk).update(rol="direccion")
        self.client.force_login(self.supervisor)
        archivo = SimpleUploadedFile("dañado.pdf", b"no es un pdf", content_type="application/pdf")
        self.client.post(reverse("entregar_informe", args=[ticket.radicado]),
                         {"nota": "Ver informe", "destino": "cliente", "informe": archivo})
        ticket.refresh_from_db()
        self.assertNotEqual(ticket.estado, Ticket.Estado.INFORME)
        self.assertFalse(EjemploRedaccion.objects.exists())
