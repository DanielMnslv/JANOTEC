"""Pruebas del módulo SECOP. No salen a internet: datos.gov.co y la API de Claude se simulan."""
import io
import json
import os
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Usuario

from . import automatico, datos_abiertos, prefiltro, revision
from .models import (Brecha, CodigoUNSPSC, DocumentoProceso, EjecucionAutomatica, Evaluacion, PerfilEmpresa,
                     Proceso)

CLAVE = "Clave-segura-1"


def registro(id_proceso="CO1.REQ.100", codigo="V1.43222600", cierre_dias=5, **extra):
    """Un registro como los que devuelve el conjunto p6dx-8zbt de datos.gov.co."""
    cierre = (timezone.now() + timedelta(days=cierre_dias)).strftime("%Y-%m-%dT%H:%M:%S.000")
    datos = {
        "id_del_proceso": id_proceso, "referencia_del_proceso": "SA-001-2026", "id_del_portafolio": "CO1.BDOS.200",
        "entidad": "ALCALDÍA DE PRUEBA", "nit_entidad": "800000000", "departamento_entidad": "Meta",
        "ciudad_entidad": "Villavicencio", "nombre_del_procedimiento": "Suministro e instalación de CCTV",
        "descripci_n_del_procedimiento": "Suministro e instalación de cámaras de seguridad y cableado estructurado",
        "modalidad_de_contratacion": "Selección abreviada de menor cuantía", "tipo_de_contrato": "Suministro",
        "fase": "Presentación de oferta", "estado_del_procedimiento": "Publicado", "precio_base": "150000000",
        "duracion": "60", "unidad_de_duracion": "Dias", "fecha_de_publicacion_del": "2026-12-10T00:00:00.000",
        "fecha_de_recepcion_de": cierre, "codigo_principal_de_categoria": codigo,
        "urlproceso": {"url": "https://community.secop.gov.co/Public/Tendering/OpportunityDetail/Index?noticeUID=CO1.NTC.1"},
    }
    datos.update(extra)
    return datos


class Respuesta(io.BytesIO):
    """Lo que devuelve urllib.request.urlopen, como gestor de contexto."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def respuesta_json(datos):
    return Respuesta(json.dumps(datos).encode("utf-8"))


class BaseSecop(TestCase):
    def setUp(self):
        self.comercial = Usuario.objects.create_user("asesor", "asesor@janotec.test", CLAVE, rol="comercial")
        self.tecnico = Usuario.objects.create_user("tec", "tec@janotec.test", CLAVE, rol="agente")
        self.perfil = PerfilEmpresa.actual()
        self.perfil.departamentos = "Meta, Huila"
        self.perfil.palabras_clave = "cctv, cableado"
        self.perfil.valor_maximo = Decimal("500000000")
        self.perfil.save()
        CodigoUNSPSC.objects.create(perfil=self.perfil, codigo="43222600", descripcion="Equipo de servicio de red")


class PermisosTests(BaseSecop):
    def test_comercial_entra_y_tecnico_no(self):
        self.client.force_login(self.comercial)
        self.assertEqual(self.client.get(reverse("secop:procesos")).status_code, 200)
        self.assertEqual(self.client.get(reverse("secop:perfil")).status_code, 200)
        self.assertEqual(self.client.get(reverse("secop:brechas")).status_code, 200)
        self.client.force_login(self.tecnico)
        self.assertEqual(self.client.get(reverse("secop:procesos")).status_code, 403)

    def test_coordinador_tic_entra(self):
        coord = Usuario.objects.create_user("coord", "c@janotec.test", CLAVE, rol="supervisor")
        self.client.force_login(coord)
        self.assertEqual(self.client.get(reverse("secop:procesos")).status_code, 200)

    def test_sin_sesion_va_a_ingresar(self):
        r = self.client.get(reverse("secop:procesos"))
        self.assertEqual(r.status_code, 302)


class DatosAbiertosTests(BaseSecop):
    def test_condiciones_filtra_abiertos_y_codigos(self):
        donde = datos_abiertos.condiciones(timezone.now(), ["43222600"], ["cctv"], [])
        self.assertIn("estado_del_procedimiento in ('Publicado','Abierto')", donde.replace(", ", ","))
        self.assertIn("codigo_principal_de_categoria like 'V1.432226%'", donde)
        self.assertIn("'%CCTV%'", donde)
        self.assertIn("Contratación directa", donde)

    def test_condiciones_escapa_comillas(self):
        donde = datos_abiertos.condiciones(timezone.now(), [], ["o'neil"], [])
        self.assertNotIn("O'NEIL", donde)

    @mock.patch("secop.datos_abiertos.urllib.request.urlopen")
    def test_traer_guarda_y_califica(self, urlopen):
        urlopen.return_value = respuesta_json([registro(), registro("CO1.REQ.101", codigo="V1.80111600")])
        nuevos, actualizados = datos_abiertos.traer(dias=7)
        self.assertEqual((nuevos, actualizados), (2, 0))
        afin = Proceso.objects.get(id_proceso="CO1.REQ.100")
        otro = Proceso.objects.get(id_proceso="CO1.REQ.101")
        self.assertEqual(afin.precio_base, Decimal("150000000"))
        self.assertEqual(afin.departamento, "Meta")
        self.assertTrue(afin.url.startswith("https://community.secop.gov.co/"))
        self.assertGreater(afin.afinidad, otro.afinidad)
        # Traer otra vez actualiza, no duplica, y no toca el seguimiento interno
        afin.seguimiento = Proceso.Seguimiento.PREPARANDO
        afin.save()
        urlopen.return_value = respuesta_json([registro(precio_base="160000000")])
        self.assertEqual(datos_abiertos.traer(dias=7), (0, 1))
        afin.refresh_from_db()
        self.assertEqual(afin.precio_base, Decimal("160000000"))
        self.assertEqual(afin.seguimiento, Proceso.Seguimiento.PREPARANDO)

    def test_traer_exige_perfil(self):
        self.perfil.codigos.all().delete()
        self.perfil.palabras_clave = ""
        self.perfil.save()
        with self.assertRaises(datos_abiertos.DatosNoDisponibles):
            datos_abiertos.traer()

    def test_no_guarda_enlaces_fuera_del_secop(self):
        campos = datos_abiertos.campos_de(registro(urlproceso={"url": "https://otro-sitio.example/x"}))
        self.assertEqual(campos["url"], "")

    @mock.patch("secop.datos_abiertos.urllib.request.urlopen")
    def test_documentos_publicados_solo_del_secop(self, urlopen):
        urlopen.return_value = respuesta_json([
            {"nombre_archivo": "Pliego.pdf", "fecha_carga": "2026-12-10T00:00:00.000",
             "url_descarga_documento": {"url": "https://community.secop.gov.co/Public/Archive/RetrieveFile/Index?DocumentId=1"}},
            {"nombre_archivo": "Raro.pdf", "url_descarga_documento": {"url": "https://malo.example/x"}},
        ])
        docs = datos_abiertos.documentos_publicados("CO1.BDOS.200")
        self.assertEqual([d["nombre"] for d in docs], ["Pliego.pdf"])

    @mock.patch("secop.datos_abiertos.urllib.request.urlopen")
    def test_vista_traer_y_agregar(self, urlopen):
        self.client.force_login(self.comercial)
        urlopen.return_value = respuesta_json([registro()])
        r = self.client.post(reverse("secop:traer"), {"dias": "7"}, follow=True)
        self.assertContains(r, "1 procesos nuevos")
        urlopen.return_value = respuesta_json([registro("CO1.REQ.555")])
        r = self.client.post(reverse("secop:agregar"), {"id_proceso": "co1.req.555"})
        p = Proceso.objects.get(id_proceso="CO1.REQ.555")
        self.assertRedirects(r, reverse("secop:proceso", args=[p.pk]))

    @mock.patch("secop.datos_abiertos.urllib.request.urlopen")
    def test_sin_conexion_avisa(self, urlopen):
        import urllib.error

        urlopen.side_effect = urllib.error.URLError("sin red")
        self.client.force_login(self.comercial)
        r = self.client.post(reverse("secop:traer"), {"dias": "7"}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Proceso.objects.count(), 0)


class PrefiltroTests(BaseSecop):
    def test_afinidad_unspsc(self):
        self.assertEqual(prefiltro.afinidad_unspsc("V1.43222600", ["43222600"])[0], 40)
        self.assertEqual(prefiltro.afinidad_unspsc("V1.43222610", ["43222600"])[0], 30)
        self.assertEqual(prefiltro.afinidad_unspsc("V1.43229900", ["43222600"])[0], 15)
        self.assertEqual(prefiltro.afinidad_unspsc("V1.80111600", ["43222600"])[0], 0)

    def test_cerrado_no_tiene_afinidad(self):
        p = Proceso.objects.create(id_proceso="X1", entidad="E", codigo_unspsc="V1.43222600",
                                   fecha_cierre=timezone.now() - timedelta(days=1))
        self.assertEqual(prefiltro.calcular(p, self.perfil)[0], 0)


def pdf_con_texto(texto="Requisito: experiencia en CCTV por 100 SMMLV. " * 40):
    """Un PDF pequeño con texto, hecho a mano para no depender de otra librería."""
    contenido = f"BT /F1 10 Tf 40 760 Td ({texto[:900]}) Tj ET".encode("latin-1")
    objetos = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(contenido) + contenido + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    salida, posiciones = io.BytesIO(), []
    salida.write(b"%PDF-1.4\n")
    for n, o in enumerate(objetos, start=1):
        posiciones.append(salida.tell())
        salida.write(b"%d 0 obj\n" % n + o + b"\nendobj\n")
    xref = salida.tell()
    salida.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1))
    for p in posiciones:
        salida.write(b"%010d 00000 n \n" % p)
    salida.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref))
    return salida.getvalue()


RESPUESTA_CLAUDE = {
    "veredicto": "no_cumple",
    "resumen": "Cumplimos el código UNSPSC, pero nos falta la certificación ISO 9001 que exige el pliego.",
    "recomendacion": "No presentarse a este; tramitar la ISO 9001 para los próximos.",
    "informacion_faltante": "",
    "requisitos": [
        {"categoria": "unspsc", "requisito": "Inscrito en 43222600", "origen": "proceso", "cita": "", "cumple": "si",
         "motivo": "Está en el RUP.", "que_falta": "", "accion": "", "brecha": ""},
        {"categoria": "certificacion", "requisito": "Certificación ISO 9001 vigente", "origen": "pliego",
         "cita": "Numeral 3.4", "cumple": "no", "motivo": "El perfil no tiene ISO 9001.",
         "que_falta": "Certificado ISO 9001:2015 vigente", "accion": "Contratar la certificación con un ente acreditado.",
         "brecha": "Certificación ISO 9001"},
        {"categoria": "rara", "requisito": "Algo", "origen": "pliego", "cita": "", "cumple": "quizas",
         "motivo": "", "que_falta": "", "accion": "", "brecha": "No debe crearse"},
    ],
}


def mensaje_claude(datos=RESPUESTA_CLAUDE, stop_reason="end_turn"):
    return SimpleNamespace(
        stop_reason=stop_reason, model="claude-opus-5-5",
        content=[SimpleNamespace(type="thinking", thinking=""),
                 SimpleNamespace(type="text", text=json.dumps(datos, ensure_ascii=False))],
        usage=SimpleNamespace(input_tokens=1200, output_tokens=800, cache_read_input_tokens=0,
                              cache_creation_input_tokens=300))


def cliente_simulado(mensaje):
    """Un anthropic.Anthropic simulado cuyo beta.messages.stream devuelve ``mensaje``."""
    flujo = mock.MagicMock()
    flujo.__enter__.return_value.get_final_message.return_value = mensaje
    cliente = mock.MagicMock()
    cliente.beta.messages.stream.return_value = flujo
    return cliente


@override_settings(MEDIA_ROOT="/tmp/janotec-pruebas-secop")
@mock.patch.dict(os.environ, {"SECOP_API_KEY": "clave-de-prueba", "SECOP_MODELO": "", "SECOP_REVISIONES_POR_DIA": "40"})
class RevisionTests(BaseSecop):
    def setUp(self):
        super().setUp()
        self.proceso = Proceso.objects.create(id_proceso="CO1.REQ.900", entidad="Gobernación", precio_base=200000000,
                                              codigo_unspsc="V1.43222600", descripcion="Cableado y CCTV")

    def test_sin_clave_no_hay_revision(self):
        with mock.patch.dict(os.environ, {"SECOP_API_KEY": ""}):
            self.assertFalse(revision.ia_disponible())
            with self.assertRaises(revision.RevisionNoDisponible):
                revision.revisar(self.proceso)

    def test_revisar_guarda_requisitos_y_brechas(self):
        cliente = cliente_simulado(mensaje_claude())
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            ev = revision.revisar(self.proceso, self.comercial)
        self.assertEqual(ev.veredicto, Evaluacion.Veredicto.NO_CUMPLE)
        self.assertEqual(ev.base, "datos")
        self.assertEqual(ev.tokens_entrada, 1500)
        self.assertEqual(ev.requisitos.count(), 3)
        raro = ev.requisitos.get(requisito="Algo")
        self.assertEqual((raro.categoria, raro.cumple), ("otro", "sin_info"))
        self.assertIsNone(raro.brecha)  # sin «no cumple», no se crea brecha
        iso = ev.requisitos.get(categoria="certificacion")
        self.assertEqual(iso.brecha.nombre, "Certificación ISO 9001")
        self.assertEqual(Brecha.objects.count(), 1)
        self.proceso.refresh_from_db()
        self.assertEqual(self.proceso.seguimiento, Proceso.Seguimiento.EN_REVISION)
        # Lo que se le pidió a Claude: modelo por defecto, respaldo del servidor, salida con esquema
        kwargs = cliente.beta.messages.stream.call_args.kwargs
        self.assertEqual(kwargs["model"], "claude-opus-5-5")
        self.assertEqual(kwargs["fallbacks"], "default")
        self.assertEqual(kwargs["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("thinking", kwargs)
        texto = json.dumps(kwargs["system"], ensure_ascii=False)
        self.assertIn("43222600", texto)  # el perfil va en el sistema

    def test_la_misma_brecha_se_suma_entre_procesos(self):
        otro = Proceso.objects.create(id_proceso="CO1.REQ.901", entidad="Alcaldía", precio_base=50000000)
        with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
            revision.revisar(self.proceso)
            revision.revisar(otro)
        self.assertEqual(Brecha.objects.count(), 1)
        self.client.force_login(self.comercial)
        r = self.client.get(reverse("secop:brechas"))
        self.assertContains(r, "Certificación ISO 9001")
        fila = r.context["brechas"][0]
        self.assertEqual((fila.veces, fila.en_juego), (2, Decimal("250000000")))

    def test_rechazo_y_corte_avisan(self):
        for razon in ("refusal", "max_tokens"):
            with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude(stop_reason=razon))):
                with self.assertRaises(revision.RevisionNoDisponible):
                    revision.revisar(self.proceso)
        self.assertEqual(Evaluacion.objects.count(), 0)

    def test_sin_saldo_avisa_claro(self):
        import anthropic

        error = anthropic.BadRequestError.__new__(anthropic.BadRequestError)
        Exception.__init__(error, "Your credit balance is too low to access the Anthropic API.")
        cliente = mock.MagicMock()
        cliente.beta.messages.stream.side_effect = error
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            with self.assertRaisesMessage(revision.RevisionNoDisponible, "saldo"):
                revision.revisar(self.proceso)

    def test_limite_diario(self):
        with mock.patch.dict(os.environ, {"SECOP_REVISIONES_POR_DIA": "1"}):
            with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
                revision.revisar(self.proceso)
                with self.assertRaisesMessage(revision.RevisionNoDisponible, "revisiones de hoy"):
                    revision.revisar(self.proceso)

    def test_con_pliego_lo_envia(self):
        DocumentoProceso.objects.create(
            proceso=self.proceso, nombre="Pliego", texto="Numeral 3.4: certificación ISO 9001. " * 200, paginas=2,
            archivo=SimpleUploadedFile("pliego.pdf", b"%PDF-1.4"))
        cliente = cliente_simulado(mensaje_claude())
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            ev = revision.revisar(self.proceso)
        self.assertEqual(ev.base, "pliego")
        contenido = cliente.beta.messages.stream.call_args.kwargs["messages"][0]["content"]
        self.assertTrue(any("Numeral 3.4" in b.get("text", "") for b in contenido))

    def test_pliego_escaneado_va_como_pdf(self):
        DocumentoProceso.objects.create(proceso=self.proceso, nombre="Escaneado", texto="", paginas=3,
                                        archivo=SimpleUploadedFile("esc.pdf", b"%PDF-1.4 escaneado"))
        cliente = cliente_simulado(mensaje_claude())
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            revision.revisar(self.proceso)
        contenido = cliente.beta.messages.stream.call_args.kwargs["messages"][0]["content"]
        self.assertTrue(any(b["type"] == "document" for b in contenido))

    def test_documentos_demasiado_largos_no_se_cortan_a_escondidas(self):
        DocumentoProceso.objects.create(proceso=self.proceso, nombre="Enorme", paginas=3000,
                                        texto="x" * (revision.MAX_CARACTERES_DOCUMENTOS + 1),
                                        archivo=SimpleUploadedFile("e.pdf", b"%PDF-1.4"))
        with self.assertRaisesMessage(revision.RevisionNoDisponible, "demasiado largos"):
            revision.revisar(self.proceso)

    def test_vista_revisar_y_ficha(self):
        self.client.force_login(self.comercial)
        with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
            r = self.client.post(reverse("secop:revisar", args=[self.proceso.pk]), follow=True)
        self.assertContains(r, "Hoy no cumplimos")
        self.assertContains(r, "Certificado ISO 9001:2015 vigente")

    def test_subir_pliego_en_pdf(self):
        self.client.force_login(self.comercial)
        archivo = SimpleUploadedFile("pliego.pdf", pdf_con_texto(), content_type="application/pdf")
        r = self.client.post(reverse("secop:proceso", args=[self.proceso.pk]),
                             {"subir": "1", "nombre": "Pliego definitivo", "archivo": archivo}, follow=True)
        self.assertEqual(r.status_code, 200)
        doc = self.proceso.documentos.get()
        self.assertEqual(doc.paginas, 1)
        self.assertIn("CCTV", doc.texto)

    def test_no_acepta_lo_que_no_es_pdf(self):
        self.client.force_login(self.comercial)
        archivo = SimpleUploadedFile("pliego.docx", b"PK....", content_type="application/octet-stream")
        self.client.post(reverse("secop:proceso", args=[self.proceso.pk]),
                         {"subir": "1", "nombre": "Pliego", "archivo": archivo})
        self.assertFalse(self.proceso.documentos.exists())


class PerfilTests(BaseSecop):
    def test_agregar_codigo_recalcula_afinidad(self):
        p = Proceso.objects.create(id_proceso="CO1.REQ.1", entidad="E", codigo_unspsc="V1.46171600",
                                   fecha_cierre=timezone.now() + timedelta(days=5))
        prefiltro.calificar(p, self.perfil)
        antes = Proceso.objects.get(pk=p.pk).afinidad
        self.client.force_login(self.comercial)
        r = self.client.post(reverse("secop:perfil_nuevo", args=["codigo"]), {"codigo": "4617-1600", "descripcion": "CCTV"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(CodigoUNSPSC.objects.filter(codigo="46171600").exists())
        self.assertGreater(Proceso.objects.get(pk=p.pk).afinidad, antes)

    def test_codigo_invalido(self):
        self.client.force_login(self.comercial)
        r = self.client.post(reverse("secop:perfil_nuevo", args=["codigo"]), {"codigo": "123"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "8 dígitos")

    def test_guardar_perfil_y_menu(self):
        self.client.force_login(self.comercial)
        datos = {"razon_social": "JANO TEC S.A.S.", "nit": "900000000", "palabras_clave": "cctv",
                 "indice_liquidez": "2.5"}
        r = self.client.post(reverse("secop:perfil"), datos)
        self.assertRedirects(r, reverse("secop:perfil"))
        self.assertEqual(PerfilEmpresa.actual().indice_liquidez, Decimal("2.50"))
        r = self.client.get(reverse("secop:procesos"))
        self.assertContains(r, reverse("secop:procesos"))

    def test_editar_brecha(self):
        b = Brecha.objects.create(clave="iso-9001", nombre="Certificación ISO 9001", categoria="certificacion")
        self.client.force_login(self.comercial)
        r = self.client.post(reverse("secop:brecha", args=[b.pk]), {
            "nombre": b.nombre, "categoria": "certificacion", "estado": "en_curso", "accion": "Contratar ente",
            "responsable": "Gerencia", "fecha_meta": "2027-03-31", "notas": ""})
        self.assertRedirects(r, reverse("secop:brechas"))
        b.refresh_from_db()
        self.assertEqual(b.estado, "en_curso")


class ComandoTests(BaseSecop):
    @mock.patch("secop.datos_abiertos.urllib.request.urlopen")
    def test_traer_secop(self, urlopen):
        from django.core.management import call_command

        urlopen.return_value = respuesta_json([registro()])
        salida = io.StringIO()
        call_command("traer_secop", "--dias", "3", stdout=salida)
        self.assertIn("1 procesos nuevos", salida.getvalue())


def archivo_publicado(id_documento, nombre, extension="pdf", tamano="50000"):
    """Un registro como los del conjunto dmgg-8hin (documentos publicados de un proceso)."""
    return {"id_documento": id_documento, "proceso": "CO1.BDOS.200", "nombre_archivo": nombre,
            "extensi_n": extension, "tamanno_archivo": tamano, "fecha_carga": "2026-12-10T19:00:00.000",
            "url_descarga_documento": {"url": "https://community.secop.gov.co/Public/Archive/RetrieveFile/Index?"
                                              f"DocumentId={id_documento}&InCommunity=False"}}


def internet_simulado(procesos, archivos, pdf=None):
    """urlopen falso: datos.gov.co responde con ``procesos`` y ``archivos``; el SECOP entrega ``pdf``."""
    def abrir(peticion, timeout=None):
        url = peticion.full_url
        if "p6dx-8zbt" in url:
            return respuesta_json(procesos)
        if "dmgg-8hin" in url:
            return respuesta_json(archivos)
        if "RetrieveFile" in url:
            return Respuesta(pdf if pdf is not None else pdf_con_texto())
        raise AssertionError(f"URL no esperada: {url}")
    return abrir


@override_settings(MEDIA_ROOT="/tmp/janotec-pruebas-secop")
@mock.patch.dict(os.environ, {"SECOP_API_KEY": "clave-de-prueba", "SECOP_MODELO": "", "SECOP_REVISIONES_POR_DIA": "40",
                              "SECOP_REVISIONES_POR_CORRIDA": "15", "SECOP_AFINIDAD_MINIMA": "30"})
@mock.patch("secop.datos_abiertos.urllib.request.urlopen")
class AutomaticoTests(BaseSecop):
    """La búsqueda y revisión automática (secop_automatico)."""

    def setUp(self):
        super().setUp()
        self.perfil.rup_vigente_hasta = timezone.localdate() + timedelta(days=200)
        self.perfil.save()
        self.archivos = [archivo_publicado("1", "Estudios previos CCTV.pdf"),
                         archivo_publicado("2", "Cedula representante.pdf"),
                         archivo_publicado("3", "Anexos pliego.rar", extension="rar"),
                         archivo_publicado("4", "CONTRATO 34 firmado.pdf")]

    def test_solo_baja_lo_que_sirve_para_revisar(self, urlopen):
        self.assertTrue(automatico.sirve({"nombre": "PLIEGO_DE_CONDICIONES_DEFINITIVO.pdf", "extension": "pdf"}))
        self.assertTrue(automatico.sirve({"nombre": "Anexo técnico.pdf", "extension": ""}))
        self.assertFalse(automatico.sirve({"nombre": "Cédula de ciudadanía.pdf", "extension": "pdf"}))
        self.assertFalse(automatico.sirve({"nombre": "Estudio previo.docx", "extension": "docx"}))
        self.assertFalse(automatico.sirve({"nombre": "Acta de inicio estudio previo.pdf", "extension": "pdf"}))
        self.assertFalse(automatico.sirve({"nombre": "Pliego.pdf", "extension": "pdf", "tamano": 10 ** 9}))

    def test_corrida_completa(self, urlopen):
        urlopen.side_effect = internet_simulado([registro()], self.archivos)
        cliente = cliente_simulado(mensaje_claude())
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            ejecucion = automatico.correr(dias=3)
        self.assertEqual((ejecucion.nuevos, ejecucion.documentos, ejecucion.revisados, ejecucion.pendientes),
                         (1, 1, 1, 0))
        self.assertIsNotNone(ejecucion.fin)
        proceso = Proceso.objects.get()
        self.assertEqual(list(proceso.documentos.values_list("nombre", "id_documento_secop")),
                         [("Estudios previos CCTV.pdf", "1")])  # ni la cédula, ni el .rar, ni el contrato
        evaluacion = proceso.ultima_evaluacion
        self.assertEqual((evaluacion.base, evaluacion.creada_por), ("pliego", None))
        self.assertIn("Requisito: experiencia en CCTV", json.dumps(
            cliente.beta.messages.stream.call_args.kwargs["messages"], ensure_ascii=False))
        # La siguiente corrida no repite la descarga ni la revisión
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            otra = automatico.correr(dias=3)
        self.assertEqual((otra.nuevos, otra.documentos, otra.revisados), (0, 0, 0))
        self.assertEqual(proceso.documentos.count(), 1)
        self.assertEqual(Evaluacion.objects.count(), 1)

    def test_revisa_de_nuevo_cuando_suben_el_pliego(self, urlopen):
        urlopen.side_effect = internet_simulado([registro()], [])
        with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
            automatico.correr()
            proceso = Proceso.objects.get()
            self.assertEqual(proceso.ultima_evaluacion.base, "datos")
            DocumentoProceso.objects.create(proceso=proceso, nombre="Pliego subido a mano", texto="Numeral 1. " * 300,
                                            paginas=2, archivo=SimpleUploadedFile("p.pdf", b"%PDF-1.4"))
            ejecucion = automatico.correr()
        self.assertEqual(ejecucion.revisados, 1)
        self.assertEqual(proceso.ultima_evaluacion.base, "pliego")

    def test_captcha_o_error_no_se_guarda_como_documento(self, urlopen):
        urlopen.side_effect = internet_simulado([registro()], self.archivos, pdf=b"<html>reCAPTCHA</html>")
        with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
            ejecucion = automatico.correr()
        self.assertEqual((ejecucion.documentos, ejecucion.revisados), (0, 1))
        self.assertEqual(DocumentoProceso.objects.count(), 0)

    def test_sin_clave_solo_trae(self, urlopen):
        urlopen.side_effect = internet_simulado([registro()], [])
        with mock.patch.dict(os.environ, {"SECOP_API_KEY": ""}):
            ejecucion = automatico.correr()
        self.assertEqual((ejecucion.nuevos, ejecucion.revisados), (1, 0))
        self.assertIn("SECOP_API_KEY", ejecucion.avisos[0])

    def test_perfil_incompleto_no_gasta_saldo(self, urlopen):
        self.perfil.rup_vigente_hasta = None
        self.perfil.save()
        urlopen.side_effect = internet_simulado([registro()], [])
        with mock.patch("anthropic.Anthropic") as anthropic:
            ejecucion = automatico.correr()
        anthropic.assert_not_called()
        self.assertEqual(ejecucion.revisados, 0)
        self.assertIn("perfil", ejecucion.avisos[0])

    def test_tope_por_corrida_y_poco_afines(self, urlopen):
        urlopen.side_effect = internet_simulado(
            [registro("CO1.REQ.1"), registro("CO1.REQ.2"),
             registro("CO1.REQ.3", codigo="V1.80111600", nombre_del_procedimiento="Aseo",
                      descripci_n_del_procedimiento="Servicio de aseo", departamento_entidad="Bolívar")], [])
        with mock.patch.dict(os.environ, {"SECOP_REVISIONES_POR_CORRIDA": "1"}):
            with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
                ejecucion = automatico.correr()
        self.assertEqual((ejecucion.nuevos, ejecucion.revisados, ejecucion.pendientes), (3, 1, 1))
        self.assertFalse(Proceso.objects.get(id_proceso="CO1.REQ.3").evaluaciones.exists())  # poco afín: no se revisa

    def test_dos_fallas_seguidas_paran_las_revisiones(self, urlopen):
        urlopen.side_effect = internet_simulado([registro("CO1.REQ.1"), registro("CO1.REQ.2"), registro("CO1.REQ.3")],
                                                [])
        with mock.patch("anthropic.Anthropic",
                        return_value=cliente_simulado(mensaje_claude(stop_reason="refusal"))) as anthropic:
            ejecucion = automatico.correr()
        self.assertEqual(anthropic.return_value.beta.messages.stream.call_count, 2)
        self.assertEqual(ejecucion.revisados, 0)
        self.assertIn("dos fallas seguidas", " ".join(ejecucion.avisos))

    def test_comando_y_lista_por_resultado(self, urlopen):
        from django.core.management import call_command

        urlopen.side_effect = internet_simulado([registro()], [])
        salida = io.StringIO()
        with mock.patch("anthropic.Anthropic", return_value=cliente_simulado(mensaje_claude())):
            call_command("secop_automatico", stdout=salida)
        self.assertIn("1 revisados", salida.getvalue())
        self.assertEqual(EjecucionAutomatica.objects.count(), 1)
        self.client.force_login(self.comercial)
        r = self.client.get(reverse("secop:procesos"), {"ver": "no_cumple"})
        self.assertContains(r, "Última búsqueda automática")
        self.assertEqual(len(r.context["procesos"]), 1)
        self.assertEqual(len(self.client.get(reverse("secop:procesos"), {"ver": "cumple"}).context["procesos"]), 0)
        self.assertEqual(len(self.client.get(reverse("secop:procesos"), {"ver": "sin_revisar"}).context["procesos"]), 0)
        r = self.client.get(reverse("secop:proceso", args=[Proceso.objects.get().pk]))
        self.assertContains(r, "revisión automática")
        self.assertContains(r, "captcha")


@mock.patch.dict(os.environ, {"OTRA_API_KEY": "clave-de-prueba"})
class ClienteIATests(TestCase):
    """config/ia.py: la conexión compartida con Claude (también la usa el asistente del Coordinador TIC)."""

    def test_texto_sin_esquema_y_sin_respaldo_en_haiku(self):
        from config import ia

        mensaje = mensaje_claude()
        mensaje.content = [SimpleNamespace(type="text", text="Hola, Daniel.")]
        cliente = cliente_simulado(mensaje)
        with mock.patch("anthropic.Anthropic", return_value=cliente) as constructor:
            r = ia.pedir("OTRA_API_KEY", sistema="Eres un asistente.", mensajes=[{"role": "user", "content": "Hola"}],
                         modelo="claude-haiku-5-5", max_tokens=500)
        self.assertEqual((r.texto, r.datos, r.tokens_salida), ("Hola, Daniel.", None, 800))
        self.assertEqual(constructor.call_args.kwargs["api_key"], "clave-de-prueba")
        kwargs = cliente.beta.messages.stream.call_args.kwargs
        self.assertNotIn("fallbacks", kwargs)
        self.assertNotIn("output_config", kwargs)

    def test_sonnet_con_respaldo_y_esfuerzo(self):
        from config import ia

        cliente = cliente_simulado(mensaje_claude())
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            ia.pedir("OTRA_API_KEY", sistema="x", mensajes=[{"role": "user", "content": "y"}],
                     modelo="claude-sonnet-5-5", esfuerzo="low")
        kwargs = cliente.beta.messages.stream.call_args.kwargs
        self.assertEqual(kwargs["fallbacks"], "default")
        self.assertEqual(kwargs["output_config"], {"effort": "low"})

    def test_sin_clave_y_tope(self):
        from config import ia

        self.assertFalse(ia.disponible("NO_EXISTE_API_KEY"))
        with self.assertRaises(ia.IANoDisponible):
            ia.pedir("NO_EXISTE_API_KEY", sistema="x", mensajes=[])
        with mock.patch.dict(os.environ, {"OTRO_TOPE": "3"}):
            self.assertEqual(ia.tope_alcanzado(3, "OTRO_TOPE", 10), (True, 3))
            self.assertEqual(ia.tope_alcanzado(2, "OTRO_TOPE", 10), (False, 3))
        self.assertEqual(ia.tope_alcanzado(0, "SIN_TOPE_DEFINIDO", 10), (False, 10))
