"""Pruebas del buzón de correos de clientes. No salen a internet: el servidor IMAP se simula."""
import os
from email.message import EmailMessage
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import EncargadoCliente, Empresa, Sede, Usuario
from tickets import mi_dia
from tickets.models import Categoria, Seguimiento, Ticket

from . import procesar as p
from .models import CorreoCliente, EstadoBuzon, MensajeLeido

CLAVE = "Clave-segura-1"
FERNANDO = "encargado@grupoejemplo.co"
_n = iter(range(1, 10_000))


def correo(remitente=f"Pedro Encargado Ávila <{FERNANDO}>", asunto="Solicitud apoyo a revisión de cámara Eds Norte",
           cuerpo="Buenos días,\n\nSolicito revisión de la cámara 3.\n\nCordialmente;\nPedro Encargado\n310 259 3001",
           html=None, adjunto=None, **cabeceras):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = remitente, "coordinacion@janotec.app", asunto
    m["Message-ID"] = f"<m{next(_n)}@grupoejemplo.co>"
    m["Date"] = "Thu, 17 Dec 2026 12:07:00 -0500"
    for k, v in cabeceras.items():
        m[k.replace("_", "-")] = v
    m.set_content(cuerpo)
    if html:
        m.add_alternative(html, subtype="html")
    if adjunto:
        m.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename=adjunto)
    return m.as_bytes()


class Base(TestCase):
    def setUp(self):
        self.gases = Empresa.objects.create(razon_social="GAS EJEMPLO S.A.", nit="1", aprueban_ingreso=FERNANDO)
        self.cusiana = Empresa.objects.create(razon_social="GAS EJEMPLO ORIENTE S.A.", nit="2", aprueban_ingreso=FERNANDO)
        self.otro = Empresa.objects.create(razon_social="Cliente Uno S.A.S.", nit="3")
        EncargadoCliente.objects.create(empresa=self.otro, nombre="Ana", correo="ana@clienteuno.co")
        self.sede = Sede.objects.create(empresa=self.otro, nombre="PRINCIPAL", ciudad="Villavicencio")
        self.coord = Usuario.objects.create_user("coord", "coordinacion@janotec.app", CLAVE, rol="supervisor",
                                                 tambien_coordinador=True)
        self.tecnico = Usuario.objects.create_user("tec", "tec@seguridadjano.com", CLAVE, rol="agente")
        self.cat = Categoria.objects.create(nombre="Mantenimiento CCTV IP")


class ProcesarTests(Base):
    def test_quien_aprueba_varias_empresas_queda_con_las_dos(self):
        r = p.procesar(correo())
        self.assertEqual(r.accion, "nuevo")
        c = r.correo
        self.assertEqual(set(c.empresas.all()), {self.gases, self.cusiana})
        self.assertIsNone(c.empresa)
        self.assertEqual((c.clase, c.estado, c.telefono), ("servicio", "nuevo", "310 259 3001"))
        self.assertEqual(c.remitente_nombre, "Pedro Encargado Ávila")
        self.assertIn("cámara 3", c.cuerpo)

    def test_cotizacion_y_adjuntos(self):
        c = p.procesar(correo(asunto="Solicitud cotización para sistema de alarma remoto", adjunto="planos.pdf")).correo
        self.assertEqual(c.clase, CorreoCliente.Clase.COTIZACION)
        self.assertEqual(c.adjuntos, ["planos.pdf"])

    def test_un_solo_cliente_queda_asignado(self):
        c = p.procesar(correo(remitente="Ana <ana@clienteuno.co>")).correo
        self.assertEqual(c.empresa, self.otro)

    def test_otra_persona_del_mismo_dominio_tambien_cuenta(self):
        c = p.procesar(correo(remitente="Luisa <lgarcia@grupoejemplo.co>")).correo
        self.assertEqual(set(c.empresas.all()), {self.gases, self.cusiana})

    def test_dominio_publico_no_se_cruza(self):
        Empresa.objects.filter(pk=self.otro.pk).update(email_contacto="cliente1@gmail.com")
        self.assertEqual(p.procesar(correo(remitente="otro@gmail.com")).motivo, "remitente sin cliente")
        self.assertEqual(p.procesar(correo(remitente="cliente1@gmail.com")).accion, "nuevo")

    def test_se_saltan_los_de_janotec_los_automaticos_y_los_desconocidos(self):
        casos = [
            (correo(remitente="Jorge Espinosa · JANOTEC <soporte@janotec.app>", asunto="[JNT-2026-000102] Servicio"),
             "de JANOTEC"),
            (correo(remitente="j.agudelo@seguridadjano.com"), "de JANOTEC"),
            (correo(remitente="SketchUp <ofertas@sketchup.com>", List_Unsubscribe="<mailto:x@sketchup.com>"),
             "automático o masivo"),
            (correo(remitente="Ana <ana@clienteuno.co>", Auto_Submitted="auto-replied"), "automático o masivo"),
            (correo(remitente="desconocido@empresa-x.com"), "remitente sin cliente"),
        ]
        for crudo, motivo in casos:
            self.assertEqual(p.procesar(crudo).motivo, motivo)
        self.assertFalse(CorreoCliente.objects.exists())
        self.assertEqual(MensajeLeido.objects.count(), len(casos))

    def test_el_mismo_mensaje_no_se_procesa_dos_veces(self):
        crudo = correo()
        p.procesar(crudo)
        self.assertEqual(p.procesar(crudo).accion, "repetido")
        self.assertEqual(CorreoCliente.objects.get().mensajes, 1)

    def test_las_respuestas_se_juntan_y_reabren_el_aviso(self):
        c = p.procesar(correo()).correo
        c.gestionar(CorreoCliente.Estado.ATENDIDO, self.coord)
        r = p.procesar(correo(asunto="RE: Re: Solicitud apoyo a revisión de cámara Eds Norte",
                              cuerpo="¿Para cuándo la visita?\n\nEl mié, 16 dic 2026 escribió:\n> Solicito revisión"))
        self.assertEqual(r.accion, "agregado")
        c.refresh_from_db()
        self.assertEqual((c.mensajes, c.estado), (2, "nuevo"))
        self.assertEqual(c.cuerpo, "¿Para cuándo la visita?")  # sin lo citado
        self.assertEqual(CorreoCliente.objects.count(), 1)

    def test_si_menciona_un_radicado_queda_unido_al_ticket(self):
        t = Ticket.objects.create(empresa=self.gases, categoria=self.cat, solicitante=self.coord, asunto="Cámara", descripcion="x",
                                  contacto_nombre="F", contacto_email=FERNANDO)
        c = p.procesar(correo(asunto=f"Re: [{t.radicado}] Servicio técnico")).correo
        self.assertEqual((c.clase, c.ticket, c.empresa), ("respuesta", t, self.gases))

    def test_solo_html(self):
        m = EmailMessage()
        m["From"], m["Subject"], m["Message-ID"] = FERNANDO, "Cámara", "<h1@x>"
        m.set_content("<p>Hola<br>La c&aacute;mara no graba</p><style>p{}</style>", subtype="html")
        self.assertEqual(p.procesar(m.as_bytes()).correo.cuerpo, "Hola\nLa cámara no graba")


class _IMAPFalso:
    """Un buzón con tres mensajes (UID 7, 8 y 9). Registra cómo se abrió la carpeta y qué se pidió."""

    def __init__(self, mensajes):
        self.mensajes = mensajes
        self.llamadas = []

    def select(self, carpeta, readonly=False):
        self.llamadas.append(("select", carpeta, readonly))
        return "OK", [b"3"]

    def response(self, codigo):
        return codigo, [b"555"]

    def uid(self, comando, *args):
        self.llamadas.append((comando, *args))
        if comando == "SEARCH":
            return "OK", [b" ".join(str(u).encode() for u in self.mensajes)]
        uid = int(args[0])
        return "OK", [(f"{uid} (UID {uid} BODY[] {{1}}".encode(), self.mensajes[uid]), b")"]

    def logout(self):
        pass


ENV = {"BUZON_IMAP_HOST": "mail.ejemplo.test", "BUZON_IMAP_USUARIO": "coordinacion@janotec.app",
       "BUZON_IMAP_CLAVE": "x"}


class ComandoTests(Base):
    def test_sin_configurar_no_hace_nada(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for v in ENV:
                os.environ.pop(v, None)
            salida = StringIO()
            call_command("revisar_buzon", stdout=salida)
        self.assertIn("no está configurado", salida.getvalue())
        self.assertFalse(EstadoBuzon.objects.exists())

    def _correr(self, falso, *args):
        salida = StringIO()
        with mock.patch.dict(os.environ, ENV), mock.patch("buzon.imap.conectar", return_value=(falso, "INBOX")):
            call_command("revisar_buzon", *args, stdout=salida)
        return salida.getvalue()

    def test_lee_en_solo_lectura_y_sigue_desde_el_ultimo(self):
        falso = _IMAPFalso({7: correo(), 8: correo(remitente="desconocido@x.com"),
                            9: correo(remitente="Ana <ana@clienteuno.co>", asunto="Cámara de la portería")})
        texto = self._correr(falso)
        self.assertIn("3 correo(s) revisado(s)", texto)
        self.assertIn(("select", "INBOX", True), falso.llamadas)
        fetch = [ll for ll in falso.llamadas if ll[0] == "FETCH"]
        self.assertTrue(fetch and all("BODY.PEEK[]" in str(ll) for ll in fetch))
        self.assertTrue(any("SINCE" in str(ll) for ll in falso.llamadas if ll[0] == "SEARCH"))
        self.assertEqual(CorreoCliente.objects.count(), 2)
        estado = EstadoBuzon.objects.get()
        self.assertEqual((estado.uidvalidity, estado.ultimo_uid, estado.error), (555, 9, ""))
        # La siguiente revisión pide desde el UID 10 y el servidor (como hacen los IMAP) devuelve el último: se ignora
        falso2 = _IMAPFalso({9: falso.mensajes[9]})
        self.assertIn("0 correo(s)", self._correr(falso2))
        self.assertIn(("SEARCH", None, "UID 10:*"), falso2.llamadas)

    def test_simular_no_guarda(self):
        texto = self._correr(_IMAPFalso({7: correo()}), "--simular")
        self.assertIn("[simulación]", texto)
        self.assertIn("nuevo: " + FERNANDO, texto)
        self.assertFalse(CorreoCliente.objects.exists())
        self.assertEqual(EstadoBuzon.objects.get().ultimo_uid, 0)

    def test_error_de_conexion_queda_registrado(self):
        import imaplib
        with mock.patch.dict(os.environ, ENV), \
                mock.patch("buzon.imap.conectar", side_effect=imaplib.IMAP4.error("LOGIN failed")):
            call_command("revisar_buzon", stdout=StringIO(), stderr=StringIO())
        self.assertIn("LOGIN failed", EstadoBuzon.objects.get().error)


class PantallasTests(Base):
    def setUp(self):
        super().setUp()
        self.c = p.procesar(correo()).correo

    def test_solo_el_coordinador_entra(self):
        self.client.force_login(self.tecnico)
        self.assertEqual(self.client.get(reverse("buzon:bandeja")).status_code, 403)
        self.client.force_login(self.coord)
        r = self.client.get(reverse("buzon:bandeja"))
        self.assertContains(r, "Solicitud apoyo a revisión de cámara")
        self.assertContains(self.client.get(self.c.get_absolute_url()), "GAS EJEMPLO ORIENTE")

    def test_sale_en_mi_dia_y_en_el_menu(self):
        grupos = {g["clave"]: g for g in mi_dia.coordinacion(self.coord)}
        self.assertEqual(len(grupos["correos"]["items"]), 1)
        self.client.force_login(self.coord)
        self.assertContains(self.client.get(reverse("buzon:bandeja")), "Correos de clientes")

    def test_crear_ticket_desde_el_correo(self):
        self.client.force_login(self.coord)
        r = self.client.get(reverse("buzon:crear_ticket", args=[self.c.pk]) + f"?empresa={self.cusiana.pk}", follow=True)
        form = r.context["form"]
        self.assertEqual(form.initial["empresa_nombre"], "GAS EJEMPLO ORIENTE S.A.")
        self.assertEqual(form.initial["contacto_email"], FERNANDO)
        self.assertEqual(form.initial["contacto_telefono"], "310 259 3001")
        self.assertContains(r, "Radicando desde el correo")
        datos = {"correo": self.c.pk, "empresa_nombre": "GAS EJEMPLO ORIENTE S.A.", "sede_nombre": "EDS NORTE",
                 "tipo": "soporte", "sistema": "Mantenimiento CCTV IP", "departamento": "Casanare", "municipio": "Yopal",
                 "direccion": "Vía Yopal", "falla_nombre": "Revisión de cámara", "descripcion": self.c.cuerpo,
                 "alturas": "no", "sst": "no", "contacto_nombre": "Pedro Encargado", "impacto": "media",
                 "contacto_telefono": "3102593001", "contacto_email": FERNANDO}
        r = self.client.post(reverse("nuevo_ticket"), datos, follow=True)
        ticket = Ticket.objects.filter(empresa=self.cusiana).first()
        self.assertIsNotNone(ticket, r.context["form"].errors if r.context and "form" in r.context else r.status_code)
        self.c.refresh_from_db()
        self.assertEqual((self.c.estado, self.c.ticket, self.c.gestionado_por), ("ticket", ticket, self.coord))
        nota = Seguimiento.objects.get(ticket=ticket, tipo=Seguimiento.Tipo.NOTA_INTERNA)
        self.assertTrue(nota.interno)
        self.assertIn(FERNANDO, nota.mensaje)
        self.assertEqual(mi_dia._correos_clientes(), [])

    def test_otro_usuario_no_puede_radicar_desde_el_correo(self):
        self.client.force_login(self.tecnico)
        r = self.client.get(reverse("nuevo_ticket") + f"?correo={self.c.pk}")
        self.assertNotContains(r, "Radicando desde el correo")

    def test_unir_a_un_ticket_descartar_y_reabrir(self):
        t = Ticket.objects.create(empresa=self.gases, categoria=self.cat, solicitante=self.coord, asunto="Cámara", descripcion="x",
                                  contacto_nombre="F", contacto_email=FERNANDO)
        self.client.force_login(self.coord)
        url = reverse("buzon:gestionar", args=[self.c.pk])
        self.client.post(url, {"accion": "vincular", "radicado": t.radicado.lower()})
        self.c.refresh_from_db()
        self.assertEqual((self.c.estado, self.c.ticket), ("ticket", t))
        self.client.post(url, {"accion": "reabrir"})
        self.client.post(url, {"accion": "descartar", "nota": "Era un saludo"})
        self.c.refresh_from_db()
        self.assertEqual((self.c.estado, self.c.nota), ("descartado", "Era un saludo"))


class ConexionTests(TestCase):
    """21/12/2026: con el correo en el mismo servidor se puede leer por 127.0.0.1 sin depender del certificado."""
    BASE = {"BUZON_IMAP_USUARIO": "buzon@ejemplo.test", "BUZON_IMAP_CLAVE": "x", "BUZON_IMAP_SSL": "0"}

    def conectar(self, host):
        from . import imap
        falso = mock.MagicMock()
        with mock.patch.dict(os.environ, dict(self.BASE, BUZON_IMAP_HOST=host)), \
                mock.patch("buzon.imap.imaplib.IMAP4", return_value=falso) as imap4:
            imap.conectar()
        return imap4, falso

    def test_local_sin_cifrado_ni_certificado(self):
        imap4, falso = self.conectar("127.0.0.1")
        imap4.assert_called_once_with("127.0.0.1", 143, timeout=30)
        falso.starttls.assert_not_called()
        falso.login.assert_called_once_with("buzon@ejemplo.test", "x")  # sin AUTH=PLAIN, LOGIN

    def test_otro_host_sigue_exigiendo_starttls(self):
        _imap4, falso = self.conectar("mail.ejemplo.test")
        falso.starttls.assert_called_once()

    def test_con_auth_plain_la_clave_viaja_tal_cual(self):
        from . import imap
        falso = mock.MagicMock(capabilities=("IMAP4REV1", "AUTH=PLAIN"))
        imap.entrar(falso, "buzon@ejemplo.test", 'cl"ave ñ#')
        _mecanismo, respuesta = falso.authenticate.call_args[0]
        self.assertEqual(respuesta(b""), b"\0buzon@ejemplo.test\0" + 'cl"ave ñ#'.encode())
        falso.login.assert_not_called()

    def test_quita_el_salto_de_linea_de_windows_en_la_clave(self):
        from . import imap
        with mock.patch.dict(os.environ, dict(self.BASE, BUZON_IMAP_HOST="127.0.0.1", BUZON_IMAP_CLAVE="secreta\r")):
            self.assertEqual(imap.configuracion()["clave"], "secreta")

    def test_usuario_que_no_es_un_correo_avisa_claro(self):
        from . import imap
        with self.assertRaisesMessage(imap.DatosInvalidos, "BUZON_IMAP_USUARIO"):
            imap.entrar(mock.MagicMock(), "el correo completo del Coordinador", "x")
