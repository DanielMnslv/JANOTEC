"""23/12/2026: para SST el correo principal de Pedro es sst@janotec.app y el secundario p.martinez@seguridadjano.com."""
import importlib

from django.apps import apps
from django.test import TestCase

from accounts.models import Usuario

from . import servicios
from .models import Contacto


class SstPrincipalTests(TestCase):
    def test_sst_va_primero_y_pedro_queda_con_el_principal(self):
        pedro = Usuario.objects.create_user("pmartinez", "p.martinez@seguridadjano.com", "Clave-segura-1", rol="sst")
        Contacto.objects.create(nombre="Pedro", email="p.martinez@seguridadjano.com", tipo="sst")
        Contacto.objects.create(nombre="Pedro", email="sst@janotec.app", tipo="sst")
        importlib.import_module("accounts.migrations.0028_pedro_correo_principal_sst").cambiar(
            apps, type("E", (), {"connection": type("C", (), {"alias": "default"})()})())
        pedro.refresh_from_db()
        self.assertEqual(pedro.email, "sst@janotec.app")
        self.assertEqual(servicios.correos_sst(), ["sst@janotec.app", "p.martinez@seguridadjano.com"])
