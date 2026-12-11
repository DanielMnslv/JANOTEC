"""Coordinador TIC con varias funciones (11/12/2026): una persona puede ser administrador, técnico y coordinador."""
import importlib

from django.apps import apps as django_apps
from django.contrib.admin.models import LogEntry
from django.test import TestCase

from accounts.models import Usuario
from cronograma.mantenimiento import correos_coordinacion
from tickets.menu import areas_propias

migracion = importlib.import_module("accounts.migrations.0022_coordinador_tic_daniel_jimenez")


class CoordinadorConVariasFuncionesTests(TestCase):
    def setUp(self):
        self.daniel = Usuario.objects.create_user(
            "djimenez", "daniel@janotec.test", "Clave-segura-1", first_name="Daniel Felipe", last_name="Jiménez Loaiza",
            is_superuser=True, tambien_tecnico=True, tambien_coordinador=True)
        self.tecnico = Usuario.objects.create_user("tec", "tec@janotec.test", "Clave-segura-1", rol="agente")

    def test_tiene_las_tres_funciones(self):
        d = self.daniel
        self.assertTrue(d.es_coordinador and d.coordina_tecnica and d.es_supervisor and d.es_personal)
        self.assertIn(d, Usuario.tecnicos())
        self.assertIn(d, Usuario.coordinadores())
        self.assertEqual(d.rol_corto, "Admin, coordinador TIC y técnico")
        self.assertIsNone(areas_propias(d))  # como administrador sigue viendo todas las áreas
        self.assertNotIn(self.tecnico, Usuario.coordinadores())

    def test_recibe_los_avisos_de_coordinacion(self):
        self.assertEqual(correos_coordinacion(), ["daniel@janotec.test"])

    def test_firma_los_informes_tecnicos(self):
        from tickets.informe import firmante

        class Borrador:
            creado_por = self.tecnico

        self.assertEqual(firmante(Borrador()), self.daniel)

    def test_sin_ser_superusuario_tambien_coordina(self):
        u = Usuario.objects.create_user("c2", "c2@janotec.test", "Clave-segura-1", rol="agente", tambien_coordinador=True)
        self.assertTrue(u.es_coordinador and u.is_staff)
        self.assertEqual(u.rol_corto, "Encargado y coordinador TIC")
        self.assertEqual(areas_propias(u), {"tecnica", "gestion"})

    def test_solo_superusuario_sin_marca_sigue_siendo_admin(self):
        u = Usuario.objects.create_user("adm", "adm@janotec.test", "Clave-segura-1", is_superuser=True)
        self.assertEqual(u.rol_corto, "Admin")
        self.assertFalse(u.coordina_tecnica)
        self.assertNotIn(u, Usuario.coordinadores())


class MigracionCoordinadorTicTests(TestCase):
    def setUp(self):
        self.daniel = Usuario.objects.create_user(
            "dmonsalve", "daniel@janotec.test", "Clave-segura-1", first_name="Daniel Felipe",
            last_name="Jiménez Loaiza", is_superuser=True, tambien_tecnico=True)
        self.guana = Usuario.objects.create_user(
            "jguana", "jguana@janotec.test", "Clave-segura-1", first_name="Juan Daniel", last_name="Guana Pineda",
            rol="supervisor", cargo="Coordinador TIC", documento="123", telefono="300")

    def test_daniel_coordina_y_guana_deja_la_coordinacion(self):
        migracion.aplicar(django_apps, None)
        self.daniel.refresh_from_db()
        self.guana.refresh_from_db()
        self.assertTrue(self.daniel.tambien_coordinador and self.daniel.tambien_tecnico and self.daniel.is_superuser)
        self.assertEqual(self.daniel.cargo, "Coordinador TIC")
        self.assertEqual(self.daniel.rol_corto, "Admin, coordinador TIC y técnico")
        self.assertEqual((self.guana.rol, self.guana.cargo, self.guana.is_staff), ("agente", "", False))
        self.assertTrue(self.guana.is_active)
        self.assertEqual((self.guana.email, self.guana.documento, self.guana.telefono), ("jguana@janotec.test", "123", "300"))
        self.assertEqual(list(Usuario.coordinadores()), [self.daniel])
        self.assertEqual(LogEntry.objects.count(), 2)

    def test_sin_coincidencia_unica_no_toca_a_nadie(self):
        Usuario.objects.create_user("otro", "o@janotec.test", "Clave-segura-1", first_name="Daniel Felipe",
                                    last_name="Monsalve Loaiza")
        migracion.aplicar(django_apps, None)
        self.daniel.refresh_from_db()
        self.assertFalse(self.daniel.tambien_coordinador)

    def test_revertir(self):
        migracion.aplicar(django_apps, None)
        migracion.revertir(django_apps, None)
        self.daniel.refresh_from_db()
        self.guana.refresh_from_db()
        self.assertFalse(self.daniel.tambien_coordinador)
        self.assertEqual((self.guana.rol, self.guana.cargo), ("supervisor", "Coordinador TIC"))
