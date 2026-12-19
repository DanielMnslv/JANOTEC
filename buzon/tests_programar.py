"""Pruebas de la lista de lo que hay que programar, sin repetir, y del correo diario del asistente (datos ficticios)."""
import os
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Empresa, Sede, Usuario
from asistente import resumen, senales
from cronograma.models import Actividad
from tickets import mi_dia
from tickets.models import Categoria, Ticket

from . import monitoreo, programar
from .models import CorreoCliente, NovedadMonitoreo

CLAVE = "Clave-segura-1"
PERSONAL = "coordinador.personal@ejemplo.test"


class Base(TestCase):
    def setUp(self):
        os.environ.pop("ASISTENTE_RESUMEN_PARA", None)
        self.hoy = timezone.localdate()
        self.pisci = Empresa.objects.create(razon_social="Piscícola Ejemplo", nit="11")
        self.fuente = Sede.objects.create(empresa=self.pisci, nombre="Fuente de Oro", abonado="7001")
        self.lopez = Sede.objects.create(empresa=self.pisci, nombre="Puerto López")
        self.energia = Empresa.objects.create(razon_social="Energía Ejemplo S.A.", nit="10")
        self.arauca = Sede.objects.create(empresa=self.energia, nombre="Arauca Norte", abonado="7138")
        self.coord = Usuario.objects.create_user("coord", "coordinacion@janotec.app", CLAVE, rol="supervisor",
                                                 tambien_coordinador=True)
        self.cliente = Usuario.objects.create_user("cli", "cli@pisci.test", CLAVE, rol="cliente")
        self.cat = Categoria.objects.create(nombre="CCTV")

    def novedad(self, sede, observacion="Camara 2 sin video", cuenta="", dias=1):
        return NovedadMonitoreo.objects.create(
            clave=f"{sede.pk if sede else cuenta}-{observacion}", cuenta=cuenta or f"CCTV {sede.nombre.upper()}",
            observacion=observacion, sede=sede, empresa=sede.empresa if sede else None,
            primera_fecha=self.hoy - timedelta(days=dias - 1), ultima_fecha=self.hoy, veces=dias)

    def correo(self, empresa, asunto, cuerpo="", clase=CorreoCliente.Clase.SERVICIO, ticket=None):
        return CorreoCliente.objects.create(hilo=asunto, remitente="fernando@pisci.test", remitente_nombre="Fernando",
                                            asunto=asunto, cuerpo=cuerpo, empresa=empresa, clase=clase, ticket=ticket)

    def ticket(self, sede, estado=Ticket.Estado.RECEPCIONADO):
        return Ticket.objects.create(empresa=sede.empresa, sede=sede, solicitante=self.cliente, categoria=self.cat,
                                     asunto="Mantenimiento de cámaras", descripcion="Revisar", estado=estado)


class ListaSinRepetirTests(Base):
    def test_correo_que_nombra_la_sede_y_central_salen_en_un_renglon(self):
        self.novedad(self.fuente)
        self.correo(self.pisci, "Cámaras caídas", "Buenos días, en la sede Fuente de Oro no se ven dos cámaras.")
        lista = programar.por_programar()
        self.assertEqual(len(lista), 1)
        r = lista[0]
        self.assertTrue(r.reportado_dos_veces)
        self.assertEqual(r.fuentes, "el cliente por correo y la central de monitoreo")
        self.assertIn("Piscícola Ejemplo · Fuente de Oro", r.renglon())
        self.assertNotIn(": ", r.renglon())

    def test_abonado_en_el_correo_tambien_ubica_la_sede(self):
        self.novedad(self.fuente)
        self.correo(self.pisci, "Alarma", "La alarma del abonado 7001 no reporta.")
        self.assertEqual(len(programar.por_programar()), 1)

    def test_cliente_con_una_sola_sede_se_junta_aunque_no_la_nombre(self):
        self.novedad(self.arauca, "Excepcion de disco duro")
        self.correo(self.energia, "Falla en grabación", "El DVR no está grabando.")
        lista = programar.por_programar()
        self.assertEqual(len(lista), 1)
        self.assertEqual(len(lista[0].correos), 1)

    def test_correo_sin_sede_de_cliente_con_varias_sedes_va_aparte(self):
        self.novedad(self.fuente)
        self.correo(self.pisci, "Cotización de cámaras", "Necesitamos cotizar dos cámaras más.",
                    clase=CorreoCliente.Clase.COTIZACION)
        lista = programar.por_programar()
        self.assertEqual(len(lista), 2)
        self.assertFalse(any(r.reportado_dos_veces for r in lista))

    def test_ticket_por_programar_absorbe_la_central_y_el_correo_del_ticket(self):
        t = self.ticket(self.fuente)
        self.novedad(self.fuente)
        self.correo(self.pisci, f"RE: {t.radicado}", "¿Cuándo vienen?", clase=CorreoCliente.Clase.RESPUESTA, ticket=t)
        lista = programar.por_programar()
        self.assertEqual(len(lista), 1)
        r = lista[0]
        self.assertEqual(r.ticket, t)
        self.assertIn(f"ticket {t.radicado} listo para programar", r.renglon())
        self.assertEqual(r.accion, "Programar")

    def test_ticket_solo_dice_cuando_se_radico(self):
        t = self.ticket(self.lopez)
        texto = programar.por_programar()[0].renglon()
        self.assertIn(f"Radicado el {timezone.localtime(t.creado):%d/%m}; ticket {t.radicado} listo para programar.", texto)
        self.assertNotIn("Lo reporta el ticket", texto)

    def test_ticket_que_ya_tiene_visita_no_sale(self):
        t = self.ticket(self.fuente)
        Actividad.objects.create(ticket=t, fecha=self.hoy + timedelta(days=3), hora_inicio="08:00", hora_fin="10:00",
                                 cliente="Piscícola Ejemplo", sede="Fuente de Oro", actividad="Mantenimiento CCTV")
        self.assertEqual(programar.por_programar(), [])

    def test_respuestas_sueltas_y_clientes_de_prueba_no_salen(self):
        self.correo(self.pisci, "Gracias", "Gracias por la visita.", clase=CorreoCliente.Clase.RESPUESTA)
        prueba = Empresa.objects.create(razon_social="PRUEBA Cliente", nit="99")
        sede = Sede.objects.create(empresa=prueba, nombre="Prueba Sede")
        self.novedad(sede)
        self.assertEqual(programar.por_programar(), [])

    def test_cuenta_sin_sede_pide_elegirla(self):
        self.novedad(None, "Nvr sin conexión", cuenta="BODEGA DESCONOCIDA")
        r = programar.por_programar()[0]
        self.assertEqual(r.accion, "Elegir sede")
        self.assertIn("falta elegir la sede", r.renglon())


class NoAvisarDosVecesTests(Base):
    def test_menu_y_mi_dia_no_repiten_la_central_ya_avisada_por_correo(self):
        self.novedad(self.fuente)
        self.novedad(self.arauca, "Disco duro")
        self.correo(self.pisci, "Cámaras", "En Fuente de Oro no hay video.")
        self.assertEqual(monitoreo.por_programar(), 1)  # solo Arauca; Fuente de Oro ya sale con el correo
        detalle = " ".join(i["detalle"] if isinstance(i, dict) else str(i) for i in mi_dia._correos_clientes())
        self.assertIn("la central de monitoreo también reporta Fuente de Oro", detalle)
        textos = " ".join(str(i) for i in mi_dia._novedades_monitoreo())
        self.assertIn("Arauca Norte", textos)
        self.assertNotIn("Fuente de Oro", textos)


class AsistenteTests(Base):
    def test_primera_alerta_es_lo_por_programar(self):
        self.novedad(self.fuente)
        alertas = senales.alertas()
        self.assertEqual(alertas[0].clave, "programar")
        self.assertEqual(alertas[0].a_dict()["ejemplos"], [])  # asuntos de correos de fuera no van a la IA
        self.client.login(username="coord", password=CLAVE)
        r = self.client.get(reverse("asistente:inicio"), {"pestana": "alertas"})
        self.assertContains(r, "Actividades por programar la próxima semana")

    def test_la_guia_lo_explica(self):
        from asistente import conocimiento
        titulos = [s.titulo for s in conocimiento.buscar("¿cómo funciona el correo diario de lo que hay que programar?")]
        self.assertIn("Correos de clientes, central de monitoreo y qué programar", titulos)


class ResumenDiarioTests(Base):
    def test_envia_solo_la_lista_al_correo_personal(self):
        self.novedad(self.fuente)
        self.correo(self.pisci, "Cámaras", "En Fuente de Oro no hay video.")
        self.novedad(self.arauca, "Disco duro")
        with mock.patch.dict(os.environ, {"ASISTENTE_RESUMEN_PARA": PERSONAL}):
            call_command("resumen_diario", "--sin-buzon", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, [PERSONAL])
        self.assertIn("2 actividades", m.subject)
        self.assertIn("1. ", m.body)
        self.assertIn("2. ", m.body)
        self.assertIn("Lo reportan el cliente por correo y la central de monitoreo", m.body)
        html = m.alternatives[0][0]
        self.assertIn("Fuente de Oro", html)
        self.assertNotIn("<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" "
                         "style=\"border-collapse:collapse;font-size:13px;margin:4px 0 18px;\">", html)

    def test_sin_nada_no_envia_y_con_siempre_si(self):
        with mock.patch.dict(os.environ, {"ASISTENTE_RESUMEN_PARA": PERSONAL}):
            call_command("resumen_diario", "--sin-buzon", stdout=StringIO())
            self.assertEqual(len(mail.outbox), 0)
            call_command("resumen_diario", "--sin-buzon", "--siempre", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("nada nuevo", mail.outbox[0].subject)

    def test_sin_variable_va_a_los_coordinadores_y_simular_no_envia(self):
        self.assertEqual(resumen.destinatarios(), ["coordinacion@janotec.app"])
        self.novedad(self.fuente)
        salida = StringIO()
        call_command("resumen_diario", "--simular", stdout=salida)
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("Fuente de Oro", salida.getvalue())

    def test_revisa_el_buzon_antes_y_sigue_si_falla(self):
        with mock.patch("asistente.management.commands.resumen_diario.call_command",
                        side_effect=RuntimeError("sin buzón")) as revisar:
            call_command("resumen_diario", "--siempre", stdout=StringIO(), stderr=StringIO())
        revisar.assert_called_once()
        self.assertEqual(len(mail.outbox), 1)
