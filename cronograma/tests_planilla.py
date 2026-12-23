"""23/12/2026: la planilla «Pensión 2026-11 · Salud 2026-12» está vigente hasta el 31/12/2026."""
import io
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from reportlab.pdfgen import canvas

from .forms import DocumentoForm, vigencia_planilla


def planilla(*lineas):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, linea in enumerate(lineas):
        c.drawString(40, 780 - 16 * i, linea)
    c.save()
    return SimpleUploadedFile("planilla.pdf", buf.getvalue(), content_type="application/pdf")


class PlanillaTests(TestCase):
    def test_manda_el_periodo_de_salud(self):
        f = planilla("Planilla integrada de aportes", "Fecha de pago 2026-12-05", "Pensión Salud", "2026-11 2026-12")
        self.assertEqual(vigencia_planilla(f), date(2026, 12, 31))

    def test_corrige_la_fecha_si_se_puso_la_de_pension(self):
        f = planilla("Pensión Salud", "2026-11 2026-12")
        form = DocumentoForm(data={"tipo": "seguridad_social", "vigente_hasta": "2026-11-30"}, files={"archivo": f})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["vigente_hasta"], date(2026, 12, 31))
