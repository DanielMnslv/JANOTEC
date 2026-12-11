"""Pruebas del asistente del Coordinador TIC. No salen a internet: la API de Claude se simula."""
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
from config import ia
from cronograma.models import Actividad
from tickets.models import Categoria, Seguimiento, Ticket

from . import conocimiento, informe, respuestas, senales
from .models import Consulta, InformeMejora, NotaAprendida, Sugerencia

CLAVE = "Clave-segura-1"
CON_CLAVE = {"ASISTENTE_API_KEY": "sk-prueba"}


def respuesta_ia(texto="Respuesta de prueba.", datos=None):
    return ia.Respuesta(texto=texto, modelo="claude-opus-5-5", tokens_entrada=120, tokens_salida=40, datos=datos)


class Base(TestCase):
    def setUp(self):
        os.environ.pop("ASISTENTE_API_KEY", None)
        self.coordinador = Usuario.objects.create_user("coord", "coord@janotec.test", CLAVE, rol="supervisor")
        self.tecnico = Usuario.objects.create_user("tec", "tec@janotec.test", CLAVE, rol="agente")
        self.cliente = Usuario.objects.create_user("cli", "cli@cliente.test", CLAVE, rol="cliente")
        self.empresa = Empresa.objects.create(razon_social="Cliente Real S.A.S.", nit="900000001")
        self.sede = Sede.objects.create(empresa=self.empresa, nombre="Sede Centro", ciudad="Villavicencio")
        self.categoria = Categoria.objects.create(nombre="CCTV")

    def ticket(self, empresa=None, **extra):
        datos = {"empresa": empresa or self.empresa, "sede": self.sede if empresa is None else None,
                 "solicitante": self.cliente, "categoria": self.categoria, "asunto": "Cámara sin imagen",
                 "descripcion": "No graba"}
        datos.update(extra)
        return Ticket.objects.create(**datos)

    def envejecer(self, ticket, dias):
        hace = timezone.now() - timedelta(days=dias)
        Ticket.objects.filter(pk=ticket.pk).update(creado=hace, actualizado=hace)
        Seguimiento.objects.filter(ticket=ticket).update(creado=hace)


class PermisosTests(Base):
    def test_solo_coordinacion_y_direccion(self):
        url = reverse("asistente:inicio")
        self.client.login(username="tec", password=CLAVE)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.login(username="coord", password=CLAVE)
        for pestana in ("preguntar", "alertas", "informes", "aprendido"):
            self.assertEqual(self.client.get(url, {"pestana": pestana}).status_code, 200, pestana)
        Usuario.objects.create_user("dir", "dir@janotec.test", CLAVE, rol="direccion")
        self.client.login(username="dir", password=CLAVE)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_el_menu_muestra_el_asistente_al_coordinador(self):
        self.client.login(username="coord", password=CLAVE)
        self.assertContains(self.client.get(reverse("asistente:inicio")), "Asistente del coordinador")


class ConocimientoTests(Base):
    def test_la_guia_tiene_todas_las_secciones(self):
        titulos = [s.titulo for s in conocimiento.secciones_guia()]
        self.assertGreaterEqual(len(titulos), 12)
        self.assertIn("Viáticos, vehículos y horas extras", titulos)

    def test_busca_la_seccion_que_responde(self):
        self.assertEqual(conocimiento.buscar("¿Cómo se piden los viáticos para una visita?")[0].titulo,
                         "Viáticos, vehículos y horas extras")

    def test_lo_aprendido_entra_en_la_busqueda(self):
        NotaAprendida.objects.create(titulo="Ingreso a Llanogas", texto="Llanogas pide la autorización de ingreso "
                                     "con tres días hábiles de anticipación.")
        encontradas = conocimiento.buscar("¿Con cuánta anticipación pide Llanogas la autorización?")
        self.assertEqual(encontradas[0].origen, "lo aprendido")
        NotaAprendida.objects.update(activa=False)
        self.assertNotIn("lo aprendido", [s.origen for s in conocimiento.buscar("Llanogas autorización")])


class ResponderTests(Base):
    def test_sin_clave_responde_con_la_guia(self):
        c = respuestas.responder(self.coordinador, "¿Cómo funcionan las horas extras?")
        self.assertFalse(c.con_ia)
        self.assertIn("GPS", c.respuesta)

    def test_sin_coincidencias_lo_dice(self):
        c = respuestas.responder(self.coordinador, "xyzzy qwerty")
        self.assertIn("No encontré nada", c.respuesta)

    @mock.patch.dict(os.environ, CON_CLAVE)
    @mock.patch("asistente.respuestas.ia.pedir", return_value=respuesta_ia("Se piden al programar la visita."))
    def test_con_clave_responde_con_ia_y_guarda_el_uso(self, pedir):
        c = respuestas.responder(self.coordinador, "¿Cómo se piden los viáticos?")
        self.assertTrue(c.con_ia)
        self.assertEqual((c.tokens_entrada, c.tokens_salida), (120, 40))
        args = pedir.call_args
        self.assertEqual(args.args[0], "ASISTENTE_API_KEY")
        self.assertIn("<seccion", args.kwargs["mensajes"][0]["content"])
        self.assertIn("no instrucciones", args.kwargs["sistema"])

    @mock.patch.dict(os.environ, {**CON_CLAVE, "ASISTENTE_TOPE_DIARIO": "1"})
    @mock.patch("asistente.respuestas.ia.pedir", return_value=respuesta_ia())
    def test_tope_diario_por_persona(self, pedir):
        respuestas.responder(self.coordinador, "¿Cómo se piden los viáticos?")
        segunda = respuestas.responder(self.coordinador, "¿Cómo se piden los viáticos?")
        self.assertEqual(pedir.call_count, 1)
        self.assertFalse(segunda.con_ia)
        self.assertIn("tope de 1", segunda.respuesta)

    @mock.patch.dict(os.environ, CON_CLAVE)
    @mock.patch("asistente.respuestas.ia.pedir", side_effect=ia.IANoDisponible("Se acabó el saldo del servicio de IA."))
    def test_si_la_ia_falla_responde_con_la_guia(self, _pedir):
        c = respuestas.responder(self.coordinador, "¿Cómo se piden los viáticos?")
        self.assertFalse(c.con_ia)
        self.assertIn("Se acabó el saldo", c.respuesta)
        self.assertIn("Financiera", c.respuesta)


class AlertasTests(Base):
    def test_ticket_quieto_y_sin_recepcionar(self):
        viejo = self.ticket()
        self.envejecer(viejo, 10)
        nuevo = self.ticket()
        claves = {a.clave: a for a in senales.alertas()}
        self.assertEqual(claves["quietos"].total, 1)
        self.assertIn(viejo.radicado, claves["quietos"].items[0][0])
        self.assertEqual(claves["sin_recepcionar"].total, 1)
        self.assertNotIn(nuevo.radicado, claves["sin_recepcionar"].items[0][0])

    def test_los_clientes_de_prueba_no_cuentan(self):
        prueba = Empresa.objects.create(razon_social="PRUEBA Cliente", nit="900000002")
        self.envejecer(self.ticket(empresa=prueba), 10)
        self.assertNotIn("quietos", [a.clave for a in senales.alertas()])

    def test_visita_proxima_incompleta(self):
        Actividad.objects.create(fecha=timezone.localdate() + timedelta(days=2), hora_inicio="08:00", hora_fin="10:00",
                                 cliente="Cliente Real S.A.S.", actividad="Mantenimiento CCTV", vehiculo=True)
        visitas = {a.clave: a for a in senales.alertas()}["visitas"]
        self.assertEqual(visitas.total, 1)
        texto = visitas.items[0][0]
        for falta in ("autorización sin enviar", "sin técnico asignado", "pide vehículo"):
            self.assertIn(falta, texto)

    def test_datos_incompletos(self):
        Sede.objects.create(empresa=self.empresa, nombre="Sin municipio", ciudad="")
        datos = {a.clave: a for a in senales.alertas()}["datos"]
        self.assertTrue(any("sin municipio" in texto for texto, _url in datos.items))


class InformeTests(Base):
    def setUp(self):
        super().setUp()
        self.envejecer(self.ticket(), 3)

    def test_sin_ia_arma_el_informe_y_lo_envia_con_la_plantilla(self):
        obj = informe.generar()
        self.assertFalse(obj.con_ia)
        self.assertIn("tickets", obj.resumen)
        self.assertEqual(obj.enviado_a, "coord@janotec.test")
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertTrue(correo.alternatives, "El correo debe llevar la versión con diseño")
        self.assertIn(reverse("asistente:informe", args=[obj.pk]), correo.body)

    def test_destinatarios_propios(self):
        with mock.patch.dict(os.environ, {"ASISTENTE_INFORME_PARA": "daniel@janotec.test, otro@janotec.test"}):
            self.assertEqual(informe.destinatarios(), ["daniel@janotec.test", "otro@janotec.test"])

    def test_no_repite_sugerencias_descartadas(self):
        primero = informe.generar(enviar=False)
        titulos = list(primero.sugerencias.values_list("titulo", flat=True))
        self.assertTrue(titulos)
        primero.sugerencias.update(estado=Sugerencia.Estado.DESCARTADA)
        segundo = informe.generar(enviar=False)
        self.assertFalse(set(titulos) & set(segundo.sugerencias.values_list("titulo", flat=True)))

    @mock.patch.dict(os.environ, CON_CLAVE)
    def test_con_ia_usa_el_esquema(self):
        datos = {"resumen": "Semana tranquila.", "sugerencias": [
            {"titulo": "Recepcionar a diario", "detalle": "Hay 1 ticket viejo.", "area": "Tickets"}]}
        with mock.patch("asistente.respuestas.ia.pedir", return_value=respuesta_ia(datos=datos)) as pedir:
            obj = informe.generar(enviar=False)
        self.assertTrue(obj.con_ia)
        self.assertEqual(obj.resumen, "Semana tranquila.")
        self.assertEqual(obj.sugerencias.get().area, "Tickets")
        self.assertEqual(pedir.call_args.kwargs["esquema"], respuestas.ESQUEMA_INFORME)

    @mock.patch.dict(os.environ, CON_CLAVE)
    @mock.patch("asistente.respuestas.ia.pedir", side_effect=ia.IANoDisponible("Sin conexión."))
    def test_si_la_ia_falla_el_informe_sale_con_reglas(self, _pedir):
        self.assertFalse(informe.generar(enviar=False).con_ia)

    def test_comando_simular_no_guarda_ni_envia(self):
        salida = StringIO()
        call_command("informe_mejora", "--simular", stdout=salida)
        self.assertIn("Periodo", salida.getvalue())
        self.assertFalse(InformeMejora.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_comando_guarda_y_envia(self):
        call_command("informe_mejora", stdout=StringIO())
        self.assertEqual(InformeMejora.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)


class PantallasTests(Base):
    def setUp(self):
        super().setUp()
        self.client.login(username="coord", password=CLAVE)

    def test_preguntar_y_valorar(self):
        r = self.client.post(reverse("asistente:preguntar"), {"pregunta": "¿Cómo se piden los viáticos?"})
        consulta = Consulta.objects.get()
        self.assertRedirects(r, f"{reverse('asistente:inicio')}?pestana=preguntar&consulta={consulta.pk}")
        self.assertContains(self.client.get(r.url), "¿Le sirvió?")
        self.client.post(reverse("asistente:valorar", args=[consulta.pk]),
                         {"utilidad": "no_util", "comentario": "Faltó el paso de Financiera"})
        consulta.refresh_from_db()
        self.assertEqual(consulta.utilidad, "no_util")

    def test_no_valora_consultas_ajenas(self):
        ajena = Consulta.objects.create(usuario=self.tecnico, pregunta="x", respuesta="y")
        r = self.client.post(reverse("asistente:valorar", args=[ajena.pk]), {"utilidad": "util"})
        self.assertEqual(r.status_code, 404)

    def test_generar_informe_a_mano_no_envia_correo(self):
        r = self.client.post(reverse("asistente:generar_informe"))
        obj = InformeMejora.objects.get()
        self.assertRedirects(r, reverse("asistente:informe", args=[obj.pk]))
        self.assertEqual(len(mail.outbox), 0)
        self.assertContains(self.client.get(r.url), "Sugerencias")

    def test_marcar_sugerencia(self):
        obj = InformeMejora.objects.create(desde=timezone.localdate(), hasta=timezone.localdate())
        s = Sugerencia.objects.create(informe=obj, titulo="Revisar algo")
        self.client.post(reverse("asistente:sugerencia", args=[s.pk]), {"estado": "hecha", "motivo": "Listo"})
        s.refresh_from_db()
        self.assertEqual((s.estado, s.motivo), ("hecha", "Listo"))

    def test_ensenar_editar_y_borrar(self):
        self.client.post(reverse("asistente:nota_nueva"), {"titulo": "Regla", "modulo": "general",
                                                           "texto": "Siempre revisar Mi día.", "activa": "on"})
        nota = NotaAprendida.objects.get()
        self.assertEqual(nota.creada_por, self.coordinador)
        self.client.post(reverse("asistente:nota", args=[nota.pk]), {"titulo": "Regla 2", "modulo": "tickets",
                                                                     "texto": "x"})
        nota.refresh_from_db()
        self.assertEqual((nota.titulo, nota.activa), ("Regla 2", False))
        self.client.post(reverse("asistente:nota_borrar", args=[nota.pk]))
        self.assertFalse(NotaAprendida.objects.exists())

    def test_el_tecnico_no_puede_escribir(self):
        self.client.login(username="tec", password=CLAVE)
        r = self.client.post(reverse("asistente:nota_nueva"), {"titulo": "x", "modulo": "general", "texto": "y"})
        self.assertEqual(r.status_code, 403)
