"""Pruebas del reporte diario de la central de monitoreo (datos ficticios)."""
from datetime import date, timedelta
from email.message import EmailMessage
from io import BytesIO

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Empresa, Sede, Usuario
from cronograma.models import Actividad
from tickets import mi_dia
from tickets.models import Categoria, Seguimiento, Ticket

from . import monitoreo
from . import procesar as p
from .models import CorreoCliente, CuentaMonitoreo, NovedadMonitoreo, ReporteMonitoreo

CLAVE = "Clave-segura-1"
E = NovedadMonitoreo.Estado


def excel(filas, fecha="FECHA: 17 DICIEMBRE 2026", completo=False):
    """Una tabla como la de la central: fecha, título, encabezado con filtro y filas (abonado puede ir vacío)."""
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.append([fecha])
    hoja.append(["ALARMAS Y CAMARAS HIKVISION - AJAX"])
    hoja.append(["ABONADO", "APP ALARMA", "# CAMARAS", "CUENTAS", "OBSERVACIONES"])
    for f in filas:
        hoja.append(list(f))
    if completo:
        hoja.append([555, "HIK-CONNET", 4, "CCTV SIN FALLAS", "OK"])
        hoja.append([None, None, None, None, None])
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


FILAS = [
    (7138, "HIK-CONNET", 2, "CCTV ARAUCA NORTE", "Excepcion De Disco Duro"),
    (None, "EZVIZ", 4, "PISCICOLA FUENTE DE ORO", "02 Camaras Sin Visual (Acopio Y Mastil)"),
    (None, "HIK-CONNET", 6, "BODEGA DESCONOCIDA", "Nvr Sin Conexión"),
]


def correo_con_excel(contenido, remitente="Monitoreo <monitoreo@seguridadjano.com>", nombre="reporte.xlsx"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = remitente, "coordinacion@janotec.app", "Novedades monitoreo"
    m["Message-ID"] = f"<r{timezone.now().timestamp()}{nombre}@seguridadjano.com>"
    m["Date"] = "Thu, 17 Dec 2026 06:00:00 -0500"
    m.set_content("Buenos días, adjunto el reporte.")
    m.add_attachment(contenido, maintype="application",
                     subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=nombre)
    return m.as_bytes()


class Base(TestCase):
    def setUp(self):
        self.arauca = Empresa.objects.create(razon_social="Energía Ejemplo S.A.", nit="10")
        self.sede_arauca = Sede.objects.create(empresa=self.arauca, nombre="Arauca Norte", abonado="7138")
        self.pisci = Empresa.objects.create(razon_social="Piscícola Ejemplo", nit="11")
        self.sede_pisci = Sede.objects.create(empresa=self.pisci, nombre="Fuente de Oro", ciudad="Fuente de Oro")
        self.otra = Sede.objects.create(empresa=self.pisci, nombre="Puerto López")
        self.coord = Usuario.objects.create_user("coord", "coordinacion@janotec.app", CLAVE, rol="supervisor",
                                                 tambien_coordinador=True)
        self.cat = Categoria.objects.create(nombre="Mantenimiento CCTV")


class LeerExcelTests(Base):
    def test_lee_fecha_columnas_y_salta_filas_sin_falla(self):
        fecha, filas = monitoreo.leer_excel(excel(FILAS, completo=True))
        self.assertEqual(fecha, date(2026, 12, 17))
        self.assertEqual(len(filas), 3)
        self.assertEqual((filas[0].abonado, filas[0].app, filas[0].camaras, filas[0].cuenta),
                         ("7138", "HIK-CONNET", "2", "CCTV ARAUCA NORTE"))

    def test_archivo_que_no_es_el_reporte(self):
        with self.assertRaises(ValueError):
            monitoreo.leer_excel(b"no es excel")
        libro = openpyxl.Workbook()
        libro.active.append(["Producto", "Precio"])
        salida = BytesIO()
        libro.save(salida)
        with self.assertRaises(ValueError):
            monitoreo.leer_excel(salida.getvalue())


class ImportarTests(Base):
    def importar(self, filas=FILAS, **kw):
        return monitoreo.importar(excel(filas, **kw), "reporte.xlsx", ReporteMonitoreo.Origen.SUBIDO, self.coord)

    def test_sede_por_abonado_por_nombre_y_sin_sede(self):
        r = self.importar()
        self.assertEqual((r.fecha, r.filas, r.nuevas, r.sin_sede), (date(2026, 12, 17), 3, 3, 1))
        a, b, c = (NovedadMonitoreo.objects.get(cuenta=f[3]) for f in FILAS)
        self.assertEqual((a.sede, a.emparejado), (self.sede_arauca, "abonado"))
        self.assertEqual((b.sede, b.emparejado), (self.sede_pisci, "nombre"))
        self.assertIsNone(c.sede)
        self.assertEqual([d["resultado"] for d in r.detalle], ["nueva"] * 3)

    def test_al_dia_siguiente_suma_dias_y_marca_lo_que_ya_no_aparece(self):
        self.importar()
        r2 = self.importar(FILAS[:2], fecha="FECHA: 18 DICIEMBRE 2026")
        self.assertEqual((r2.nuevas, r2.repetidas), (0, 2))
        a = NovedadMonitoreo.objects.get(cuenta=FILAS[0][3])
        self.assertEqual((a.veces, a.primera_fecha, a.ultima_fecha), (2, date(2026, 12, 17), date(2026, 12, 18)))
        c = NovedadMonitoreo.objects.get(cuenta=FILAS[2][3])
        self.assertEqual(c.ausente_desde, date(2026, 12, 18))
        self.assertEqual(NovedadMonitoreo.objects.count(), 3)

    def test_mismo_dia_por_correo_y_subido_se_cruzan_sin_duplicar(self):
        por_correo = p.procesar(correo_con_excel(excel(FILAS[:2])))
        self.assertEqual(por_correo.accion, "reporte")
        r = self.importar()
        self.assertEqual([d["resultado"] for d in r.detalle], ["mismo_dia", "mismo_dia", "nueva"])
        self.assertEqual(NovedadMonitoreo.objects.get(cuenta=FILAS[0][3]).veces, 1)
        self.client.force_login(self.coord)
        pagina = self.client.get(reverse("buzon:reporte", args=[r.pk]))
        self.assertContains(pagina, "Ya llegó en otro reporte de hoy")
        self.assertContains(pagina, "llegó por correo")

    def test_asignar_sede_queda_para_los_proximos_reportes(self):
        self.importar()
        c = NovedadMonitoreo.objects.get(cuenta=FILAS[2][3])
        self.client.force_login(self.coord)
        self.client.post(reverse("buzon:novedad_gestionar", args=[c.pk]), {"accion": "sede", "sede": self.otra.pk})
        c.refresh_from_db()
        self.assertEqual((c.sede, c.emparejado), (self.otra, "cuenta"))
        self.assertTrue(CuentaMonitoreo.objects.filter(sede=self.otra).exists())
        self.importar(FILAS[2:], fecha="FECHA: 18 DICIEMBRE 2026")
        self.assertEqual(NovedadMonitoreo.objects.filter(cuenta=FILAS[2][3]).count(), 1)
        self.assertEqual(NovedadMonitoreo.objects.get(cuenta=FILAS[2][3]).veces, 2)


class CorreoDeLaCentralTests(Base):
    def test_externo_no_cuenta_salvo_que_este_configurado(self):
        crudo = correo_con_excel(excel(FILAS), remitente="central@gmail.com")
        self.assertNotEqual(p.procesar(crudo).accion, "reporte")
        with self.settings():
            import os
            os.environ["BUZON_CENTRAL_REMITENTES"] = "central@gmail.com"
            try:
                r = p.procesar(correo_con_excel(excel(FILAS), remitente="central@gmail.com", nombre="otro.xlsx"))
            finally:
                del os.environ["BUZON_CENTRAL_REMITENTES"]
        self.assertEqual(r.accion, "reporte")
        self.assertEqual(r.reporte.origen, ReporteMonitoreo.Origen.CORREO)

    def test_un_excel_cualquiera_de_janotec_se_ignora(self):
        libro = openpyxl.Workbook()
        libro.active.append(["Producto", "Precio"])
        salida = BytesIO()
        libro.save(salida)
        r = p.procesar(correo_con_excel(salida.getvalue()))
        self.assertEqual(r.motivo, "de JANOTEC")
        self.assertFalse(ReporteMonitoreo.objects.exists())


class VistasTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.coord)

    def test_subir_y_ver_el_cruce_con_correos_tickets_y_visitas(self):
        CorreoCliente.objects.create(hilo="x", remitente="ana@energia.co", asunto="Cámara de la portería",
                                     empresa=self.arauca)
        t = Ticket.objects.create(empresa=self.arauca, sede=self.sede_arauca, categoria=self.cat, solicitante=self.coord, asunto="Revisar NVR",
                                  descripcion="-", estado=Ticket.Estado.RECEPCIONADO)
        hoy = timezone.localdate()
        Actividad.objects.create(ticket=t, fecha=hoy + timedelta(days=2), hora_inicio="08:00", hora_fin="10:00",
                                 cliente="Energía Ejemplo", sede="Arauca Norte", actividad="Mantenimiento CCTV")
        archivo = SimpleUploadedFile("reporte.xlsx", excel(FILAS))
        r = self.client.post(reverse("buzon:monitoreo_subir"), {"archivo": archivo})
        reporte = ReporteMonitoreo.objects.get()
        self.assertRedirects(r, reverse("buzon:reporte", args=[reporte.pk]))
        pagina = self.client.get(reverse("buzon:monitoreo"))
        self.assertContains(pagina, "Excepcion De Disco Duro")
        self.assertContains(pagina, "Cámara de la portería")
        self.assertContains(pagina, t.radicado)
        self.assertContains(pagina, "Visita programada")
        self.assertContains(pagina, "Cuentas sin sede")

    def test_archivo_equivocado(self):
        r = self.client.post(reverse("buzon:monitoreo_subir"),
                             {"archivo": SimpleUploadedFile("reporte.pdf", b"%PDF")}, follow=True)
        self.assertContains(r, "Excel .xlsx")
        self.assertFalse(ReporteMonitoreo.objects.exists())

    def test_radicar_desde_las_novedades_y_cerrar_con_el_ticket(self):
        monitoreo.importar(excel(FILAS), "r.xlsx", ReporteMonitoreo.Origen.SUBIDO, self.coord)
        n = NovedadMonitoreo.objects.get(cuenta=FILAS[0][3])
        r = self.client.get(reverse("buzon:monitoreo_radicar") + f"?novedades={n.pk}", follow=True)
        self.assertContains(r, "Radicando 1 novedad")
        form = r.context["form"]
        self.assertEqual(form.initial["empresa_nombre"], "Energía Ejemplo S.A.")
        self.assertEqual(form.initial["sede_nombre"], "Arauca Norte")
        self.assertIn("Excepcion De Disco Duro", form.initial["descripcion"])
        # el cronograma la muestra mientras no tenga ticket
        semana = self.client.get(reverse("cronograma:semana"))
        self.assertContains(semana, "Central de monitoreo sin ticket")
        t = Ticket.objects.create(empresa=self.arauca, sede=self.sede_arauca, categoria=self.cat, solicitante=self.coord, asunto="x",
                                  descripcion="-")
        monitoreo.ticket_creado([n], t, self.coord)
        n.refresh_from_db()
        self.assertEqual((n.estado, n.ticket), (E.TICKET, t))
        self.assertTrue(Seguimiento.objects.filter(ticket=t, interno=True, mensaje__contains="central").exists())
        self.assertTrue(n.pendiente)
        Ticket.objects.filter(pk=t.pk).update(estado=Ticket.Estado.CERRADO)
        self.assertFalse(monitoreo.pendientes().filter(pk=n.pk).exists())

    def test_menu_y_mi_dia(self):
        monitoreo.importar(excel(FILAS), "r.xlsx", ReporteMonitoreo.Origen.SUBIDO, self.coord)
        self.assertEqual(monitoreo.por_programar(), 3)
        grupos = {g["clave"]: g for g in mi_dia.coordinacion(self.coord)}
        self.assertEqual(len(grupos["monitoreo"]["items"]), 3)
        r = self.client.get(reverse("buzon:monitoreo"))
        tecnica = next(g for g in r.context["menu"]["propios"] if g.clave == "tecnica")
        enlace = next(e for e in tecnica.enlaces if e.nombre == "Novedades de monitoreo")
        self.assertTrue(enlace.activo)
        self.assertEqual(enlace.contador, 3)

    def test_resuelta_y_solo_coordinador(self):
        monitoreo.importar(excel(FILAS), "r.xlsx", ReporteMonitoreo.Origen.SUBIDO, self.coord)
        n = NovedadMonitoreo.objects.get(cuenta=FILAS[0][3])
        self.client.post(reverse("buzon:novedad_gestionar", args=[n.pk]), {"accion": "resuelta"})
        n.refresh_from_db()
        self.assertEqual(n.estado, E.RESUELTA)
        tecnico = Usuario.objects.create_user("tec", "tec@seguridadjano.com", CLAVE, rol="agente")
        self.client.force_login(tecnico)
        self.assertEqual(self.client.get(reverse("buzon:monitoreo")).status_code, 403)
