"""Propuestas enviadas a los clientes por correo: se detectan, se lee el PDF y se asignan al ticket (26/12/2026)."""
import io
from email.message import EmailMessage

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from accounts.models import Empresa, Sede, Usuario
from comercial.models import FichaComercial, PropuestaVersion
from tickets.models import Categoria, Ticket

from . import procesar as p
from .models import PropuestaCorreo

CLAVE = "Clave-Segura-123"


def pdf_propuesta(codigo="PE-2026-12-015-V1", nit="800.016.505-1", valor="$ 12.345.678"):
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=letter)
    y = 700
    for linea in ("PROPUESTA ECONÓMICA — MEDIOS TECNOLÓGICOS", f"N° Propuesta: {codigo}", "Cliente: INPARME S.A.S",
                  "Sede: Cabuyaro", f"NIT: {nit}", "Objeto: Ampliación del sistema de CCTV planta Cabuyaro",
                  f"TOTAL (sin IVA): {valor}", "IVA: $ 2.345.679"):
        c.drawString(72, y, linea)
        y -= 20
    c.save()
    return b.getvalue()


def correo_propuesta(remitente="Comercial JANOTEC <comercial@janotec.app>", para="sistemas@inparme.com.co",
                     asunto="Propuesta ampliación CCTV", nombre="PE-2026-12-015-V1.pdf", pdf=None, cuerpo="Adjuntamos la propuesta."):
    m = EmailMessage()
    m["From"], m["To"], m["Cc"], m["Subject"] = remitente, para, "coordinadortic@janotec.app", asunto
    m["Message-ID"] = f"<{abs(hash(asunto + nombre))}@janotec.app>"
    m.set_content(cuerpo)
    m.add_attachment(pdf or pdf_propuesta(), maintype="application", subtype="pdf", filename=nombre)
    return m.as_bytes()


class PropuestasCorreoTests(TestCase):
    def setUp(self):
        self.inparme = Empresa.objects.create(razon_social="INPARME S.A.S", nit="800016505-1")
        self.sede = Sede.objects.create(empresa=self.inparme, nombre="Cabuyaro", ciudad="Cabuyaro")
        self.coord = Usuario.objects.create_user("coord", "coordinadortic@janotec.app", CLAVE, rol="supervisor",
                                                 tambien_coordinador=True)
        self.comercial = Usuario.objects.create_user("com", "comercial@janotec.app", CLAVE, rol="comercial")
        cat = Categoria.objects.create(nombre="CCTV")
        self.viejo = Ticket.objects.create(empresa=self.inparme, sede=self.sede, solicitante=self.coord, categoria=cat,
                                           asunto="Mantenimiento alarma", descripcion="x")
        self.ticket = Ticket.objects.create(empresa=self.inparme, sede=self.sede, solicitante=self.coord, categoria=cat,
                                            asunto="Ampliación de cámaras CCTV planta", descripcion="Cotizar ampliación")
        FichaComercial.objects.create(ticket=self.ticket, etapa=FichaComercial.Etapa.ELABORANDO)

    def test_lee_el_pdf(self):
        from .propuestas import leer_pdf
        d = leer_pdf(pdf_propuesta())
        self.assertEqual(d["codigo"], "PE-2026-12-015-V1")
        self.assertEqual(d["valor"], 12345678)
        self.assertEqual(d["nit"], "800016505-1")
        self.assertTrue(d["es_propuesta"])

    def test_desde_la_bandeja_con_copia_y_asignar(self):
        r = p.procesar(correo_propuesta())
        self.assertEqual(r.accion, "propuesta")
        pc = PropuestaCorreo.objects.get()
        self.assertEqual((pc.codigo, pc.valor, pc.empresa, pc.ticket), ("PE-2026-12-015-V1", 12345678, self.inparme, self.ticket))
        self.assertEqual(p.procesar(correo_propuesta()).accion, "repetido")
        self.client.force_login(self.coord)
        self.assertContains(self.client.get(reverse("buzon:propuestas")), "PE-2026-12-015-V1")
        self.client.post(reverse("buzon:propuesta_gestionar", args=[pc.pk]), {"accion": "asignar", "ticket": self.ticket.pk})
        pc.refresh_from_db()
        self.ticket.refresh_from_db()
        v = PropuestaVersion.objects.get()
        self.assertEqual((pc.estado, v.ficha.ticket, v.codigo, v.valor, v.enviada_por), ("asignada", self.ticket,
                                                                                       "PE-2026-12-015-V1", 12345678, self.comercial))
        self.assertTrue(v.archivo.es_propuesta)
        self.assertEqual(self.ticket.estado, Ticket.Estado.PROPUESTA_ENVIADA)
        self.assertEqual(self.ticket.ficha.etapa, FichaComercial.Etapa.ENVIADA)
        self.assertEqual(len(mail.outbox), 0)  # al cliente no se le envía nada

    def test_carpeta_de_enviados_radicado_y_repetida(self):
        r = p.procesar_enviado(correo_propuesta(asunto=f"Propuesta {self.viejo.radicado}", nombre="Cotizacion alarma.pdf",
                                                pdf=pdf_propuesta("PE-2026-12-020-V1")), "INBOX.Sent")
        self.assertEqual(r.accion, "propuesta")
        pc = PropuestaCorreo.objects.get()
        self.assertEqual(pc.ticket, self.viejo)
        self.assertIn("radicado", pc.motivo)
        # Ya registrada en la plataforma: queda asignada sola, sin duplicar
        PropuestaVersion.objects.create(ficha=FichaComercial.objects.get(ticket=self.ticket), numero=1,
                                        codigo="PE-2026-12-030-V1", enviada=pc.enviada)
        p.procesar_enviado(correo_propuesta(asunto="Otra", nombre="PE-2026-12-030-V1.pdf", pdf=pdf_propuesta("PE-2026-12-030-V1")))
        otra = PropuestaCorreo.objects.get(codigo="PE-2026-12-030-V1")
        self.assertEqual((otra.estado, otra.ticket), ("asignada", self.ticket))
        # Un correo enviado sin propuesta no deja nada
        self.assertEqual(p.procesar_enviado(correo_propuesta(asunto="Hola", nombre="foto.pdf", pdf=b"%PDF-1.4 nada")).accion, "ignorado")

    def test_cotizacion_de_un_proveedor_no_es_propuesta_nuestra(self):
        r = p.procesar(correo_propuesta(remitente="Ventas <ventas@proveedor.com>", para="coordinadortic@janotec.app"))
        self.assertNotEqual(r.accion, "propuesta")
        self.assertFalse(PropuestaCorreo.objects.exists())


class CarpetaEnviadosTests(TestCase):
    def test_detecta_la_carpeta_marcada_sent_o_por_nombre(self):
        from unittest import mock

        from . import imap

        class Falsa:
            def __init__(self, lineas):
                self.lineas = lineas

            def list(self):
                return "OK", self.lineas

        with mock.patch.dict("os.environ", {"BUZON_IMAP_CARPETA_ENVIADOS": ""}):
            self.assertEqual(imap.carpeta_enviados(Falsa([b'(\\HasNoChildren) "." INBOX', b'(\\HasNoChildren \\Sent) "." "INBOX.Sent"'])), "INBOX.Sent")
            self.assertEqual(imap.carpeta_enviados(Falsa([b'(\\HasNoChildren) "/" INBOX', b'(\\HasNoChildren) "/" Enviados'])), "Enviados")
        with mock.patch.dict("os.environ", {"BUZON_IMAP_CARPETA_ENVIADOS": "0"}):
            self.assertIsNone(imap.carpeta_enviados(Falsa([])))


class EmojisTests(TestCase):
    def test_correo_con_emojis_no_rompe(self):
        from .procesar import sin_emojis
        self.assertEqual(sin_emojis("👤 Juan Pérez 📞 310 listo"), " Juan Pérez  310 listo")


class SinNitTests(PropuestasCorreoTests):
    def test_cliente_sin_nit_y_correo_raro_no_detienen(self):
        from unittest import mock
        Empresa.objects.filter(pk=self.inparme.pk).update(nit=None) if Empresa._meta.get_field("nit").null else None
        Empresa.objects.create(razon_social="Otra S.A.S", nit="")
        self.assertEqual(p.procesar_enviado(correo_propuesta()).accion, "propuesta")
        with mock.patch("buzon.propuestas.registrar", side_effect=ValueError("PDF raro")):
            r = p.procesar_enviado(correo_propuesta(asunto="Raro"))
        self.assertEqual(r.motivo, "error al leer la propuesta")


class FiltrosTests(PropuestasCorreoTests):
    def test_repetidas_informes_y_empresa_propia(self):
        p.procesar_enviado(correo_propuesta())
        p.procesar_enviado(correo_propuesta(asunto="Reenvío", cuerpo="Otra vez"))
        self.assertEqual(PropuestaCorreo.objects.count(), 1)
        for nombre in ("Informe_tecnico_JNT-2026-000099_BORRADOR.pdf", "Solicitud_Cotizacion_Tecnologia.pdf",
                       "A-PCO-FT-12 RFP Mantenimiento.pdf", "INFORME DE REQUERIMIENTOS TECNICOS.pdf"):
            p.procesar_enviado(correo_propuesta(asunto=nombre, nombre=nombre, pdf=pdf_propuesta(codigo="sin código")))
        self.assertEqual(PropuestaCorreo.objects.count(), 1)
        Empresa.objects.create(razon_social="JANO TEC S.A.S", nit="900123456", es_del_grupo=True)
        from .propuestas import empresa_probable
        self.assertIsNone(empresa_probable("900123456", [], "JANO TEC S.A.S"))


class NombreClienteTests(TestCase):
    def test_nombre_corto_y_sede_probable(self):
        from .models import CorreoCliente, nombre_corto
        self.assertEqual(nombre_corto("GASES DEL LLANO S.A. EMPRESA DE SERVICIOS PUBLICOS BIC"), "Gases del Llano")
        self.assertEqual(nombre_corto("GASES DEL CUSIANA S.A.S. EMPRESA DE SERVICIOS PUBLICOS BIC"), "Gases del Cusiana")
        self.assertEqual(nombre_corto("Servicios Postales Nacionales S.A.S."), "Servicios Postales Nacionales")
        a = Empresa.objects.create(razon_social="GASES DEL LLANO S.A. EMPRESA DE SERVICIOS PUBLICOS BIC", nit="1")
        b = Empresa.objects.create(razon_social="GASES DEL CUSIANA S.A.S. EMPRESA DE SERVICIOS PUBLICOS BIC", nit="2")
        Sede.objects.create(empresa=a, nombre="EDS El Yopo", ciudad="Yopal")
        c = CorreoCliente.objects.create(hilo="x", remitente="f@grupodellano.com", asunto="Re: Solicitud apoyo cámara Eds El Yopo")
        c.empresas.set([a, b])
        self.assertEqual(c.cliente, "Gases del Llano · sede EDS El Yopo (probable)")
        c2 = CorreoCliente.objects.create(hilo="y", remitente="f@grupodellano.com", asunto="Re: Solicitud revisión alarmas")
        c2.empresas.set([a, b])
        self.assertEqual(sorted(c2.cliente.split(" / ")), ["Gases del Cusiana", "Gases del Llano"])
