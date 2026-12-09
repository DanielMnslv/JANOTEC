"""Pantalla «Borrar datos de prueba» (accounts/borrar_pruebas.py, 09/12/2026)."""
import shutil
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import prueba
from accounts.models import Empresa, Sede, Usuario
from inventario.models import Insumo, Proveedor
from tickets.models import Categoria, Ticket

CARPETA = tempfile.mkdtemp()


@override_settings(BASE_DIR=Path(CARPETA), MEDIA_ROOT=CARPETA, CORREO_CLIENTES_PRUEBA="",
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BorrarPruebasTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(CARPETA, ignore_errors=True)

    def setUp(self):
        self.admin = Usuario.objects.create_superuser("admin", "admin@janotec.test", "Clave-segura-1")
        cat = Categoria.objects.create(nombre="Mantenimiento CCTV IP")
        prueba.asegurar_usuarios()
        pr = Empresa.objects.get(razon_social="PRUEBA")
        Ticket.objects.create(empresa=pr, sede=pr.sedes.first(), solicitante=Usuario.objects.get(username="prueba.cliente"),
                              categoria=cat, asunto="PRUEBA cámara", descripcion="x")
        Proveedor.objects.create(razon_social="PRUEBA PROVEEDOR YURI", nit="PRUEBA-YURI")
        Insumo.objects.create(codigo="PRUEBA-CABLE", descripcion="PRUEBA Cable")
        # Lo real
        self.real = Empresa.objects.create(razon_social="Negratin Colombia S.A.S", nit="900")
        sede = Sede.objects.create(empresa=self.real, nombre="Bodega LOCARGO")
        cliente = Usuario.objects.create_user("cliente.negratin", "c@negratin.co", "Clave-segura-1", rol="cliente",
                                              empresa=self.real)
        self.ticket_real = Ticket.objects.create(empresa=self.real, sede=sede, solicitante=cliente, categoria=cat,
                                                 asunto="Desmonte de cámaras", descripcion="x")
        Proveedor.objects.create(razon_social="Hikvision Colombia", nit="901")
        Insumo.objects.create(codigo="CAB-UTP", descripcion="Cable UTP Cat6")
        self.client.force_login(self.admin)

    def test_solo_superusuario(self):
        tec = Usuario.objects.create_user("tec", "t@x.co", "Clave-segura-1", rol="supervisor")
        self.client.force_login(tec)
        self.assertEqual(self.client.get(reverse("borrar_pruebas")).status_code, 403)

    def test_la_simulacion_no_borra_nada(self):
        r = self.client.get(reverse("borrar_pruebas"))
        self.assertContains(r, "Usuarios de prueba")
        self.assertGreater(r.context["total"], 10)
        self.assertTrue(Empresa.objects.filter(razon_social="PRUEBA").exists())
        self.assertTrue(Usuario.objects.filter(username="prueba.cliente").exists())

    def test_sin_la_frase_no_borra(self):
        self.client.post(reverse("borrar_pruebas"), {"confirmacion": "si"})
        self.assertTrue(Empresa.objects.filter(razon_social="PRUEBA").exists())

    def test_borra_lo_de_prueba_conserva_lo_real_y_respalda(self):
        r = self.client.post(reverse("borrar_pruebas"), {"confirmacion": "borrar pruebas"}, follow=True)
        self.assertContains(r, "No queda nada de prueba")
        self.assertFalse(Empresa.objects.filter(razon_social="PRUEBA").exists())
        self.assertFalse(Usuario.objects.filter(username__startswith="prueba.").exists())
        self.assertFalse(Proveedor.objects.filter(razon_social__startswith="PRUEBA").exists())
        self.assertFalse(Insumo.objects.filter(codigo__startswith="PRUEBA").exists())
        self.assertTrue(Ticket.objects.filter(pk=self.ticket_real.pk).exists())
        self.assertTrue(Proveedor.objects.filter(razon_social="Hikvision Colombia").exists())
        self.assertTrue(Insumo.objects.filter(codigo="CAB-UTP").exists())
        self.assertTrue(Usuario.objects.filter(username="admin").exists())
        self.assertTrue(list((Path(CARPETA) / "respaldos").glob("antes_de_limpiar_*.json.gz")))

    def test_actuar_como_apagado(self):
        self.assertEqual(self.client.get(reverse("probar_como")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("mi_dia")), "Actuar como otra área")
