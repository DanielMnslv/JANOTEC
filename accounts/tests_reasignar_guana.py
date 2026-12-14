"""Guana ya no trabaja en Jano Tec (11/12/2026): todo lo suyo pasa a Daniel y su usuario se elimina."""
import importlib
from datetime import time, timedelta

from django.apps import apps as django_apps
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone

from accounts.models import Empresa, Usuario
from cronograma.models import Actividad, ReporteHorasExtra
from tickets.models import Categoria, Seguimiento, Ticket

migracion = importlib.import_module("accounts.migrations.0026_reasignar_guana_a_daniel")


class ReasignarGuanaTests(TestCase):
    def setUp(self):
        self.daniel = Usuario.objects.create_user(
            "dmonsalve", "daniel@janotec.test", "Clave-segura-1", first_name="Daniel Felipe",
            last_name="Jiménez Loaiza", is_superuser=True, tambien_tecnico=True, tambien_coordinador=True)
        self.guana = Usuario.objects.create_user(
            "jguana", "jguana@janotec.test", "Clave-segura-1", first_name="Juan Daniel", last_name="Guana Pineda",
            rol="agente")
        self.otro = Usuario.objects.create_user("tec", "tec@janotec.test", "Clave-segura-1", rol="agente")
        emp = Empresa.objects.create(razon_social="Cliente", nit="9")
        cat = Categoria.objects.create(nombre="CCTV")
        base = dict(empresa=emp, categoria=cat, descripcion="x")
        # Guana como solicitante (PROTECT, lo que impedía borrarlo), quien radicó y técnico asignado
        self.t1 = Ticket.objects.create(asunto="Cámara", tipo="soporte", solicitante=self.guana,
                                        radicado_por=self.guana, asignado_a=self.guana, **base)
        self.t2 = Ticket.objects.create(asunto="Otro", tipo="soporte", solicitante=self.otro, asignado_a=self.otro, **base)
        self.seg = Seguimiento.objects.create(ticket=self.t1, autor=self.guana, mensaje="Revisado")
        hoy = timezone.localdate()
        self.a1 = Actividad.objects.create(ticket=self.t1, fecha=hoy, hora_inicio=time(8), hora_fin=time(10),
                                           cliente="Cliente", actividad="Visita")
        self.a1.encargados.add(self.guana, self.daniel)  # ya estaban los dos: Daniel queda una sola vez
        self.a2 = Actividad.objects.create(ticket=self.t1, fecha=hoy + timedelta(days=1), hora_inicio=time(8),
                                           hora_fin=time(10), cliente="Cliente", actividad="Visita 2")
        self.a2.encargados.add(self.guana, self.otro)
        tipo = ContentType.objects.get_for_model(Ticket)
        self.log = LogEntry.objects.create(user=self.guana, content_type=tipo, object_id=str(self.t1.pk),
                                           object_repr="Cámara", action_flag=CHANGE,
                                           change_message='[{"changed": {"fields": ["Asunto"]}}]')

    def correr(self):
        return migracion.reasignar(django_apps, None, imprimir=False)

    def test_todo_pasa_a_daniel_y_guana_se_elimina(self):
        r = self.correr()
        self.assertTrue(r["eliminado"])
        self.assertFalse(Usuario.objects.filter(username="jguana").exists())
        self.t1.refresh_from_db()
        self.assertEqual((self.t1.solicitante, self.t1.radicado_por, self.t1.asignado_a), (self.daniel,) * 3)
        self.t2.refresh_from_db()
        self.assertEqual(self.t2.asignado_a, self.otro)  # lo de otros no se toca
        self.assertEqual(Seguimiento.objects.get(pk=self.seg.pk).autor, self.daniel)
        self.assertEqual(list(self.a1.encargados.all()), [self.daniel])
        self.assertEqual(set(self.a2.encargados.all()), {self.daniel, self.otro})
        log = LogEntry.objects.get(pk=self.log.pk)
        self.assertEqual(log.user, self.daniel)
        self.assertTrue(log.change_message.startswith("Hecho por Juan Daniel Guana Pineda."))
        self.assertIn("Asunto", log.change_message)
        resumen = LogEntry.objects.filter(object_id=str(self.daniel.pk)).latest("pk").change_message
        self.assertIn("quedó eliminado", resumen)
        self.assertEqual(sum(r["conteo"].values()), 7)  # solicitante, radicó, asignado, seguimiento, 2 actividades, log

    def test_con_horas_extras_suyas_queda_inactivo_sin_acceso(self):
        horas = ReporteHorasExtra.objects.create(colaborador=self.guana, fecha=timezone.localdate(),
                                                 hora_salida="22:00", hora_llegada="23:30", cliente="Cliente")
        r = self.correr()
        self.assertFalse(r["eliminado"])
        g = Usuario.objects.get(username="jguana")
        self.assertFalse(g.is_active or g.is_superuser or g.is_staff or g.has_usable_password())
        self.assertEqual(ReporteHorasExtra.objects.get(pk=horas.pk).colaborador, g)  # sus horas siguen siendo suyas
        self.t1.refresh_from_db()
        self.assertEqual(self.t1.solicitante, self.daniel)
        self.assertFalse(self.client.login(username="jguana", password="Clave-segura-1"))

    def test_sin_daniel_no_toca_nada(self):
        self.daniel.first_name = "Otro"
        self.daniel.save()
        self.assertEqual(self.correr(), {})
        self.assertTrue(Usuario.objects.filter(username="jguana").exists())

    def test_con_los_modelos_historicos_de_la_migracion(self):
        """Como corre de verdad en ``migrate``: con el estado de los modelos en esta migración."""
        from django.db import connection
        from django.db.migrations.loader import MigrationLoader

        estado = MigrationLoader(connection).project_state(("accounts", "0026_reasignar_guana_a_daniel"), at_end=False)
        self.assertGreater(len(migracion.campos_a_usuario(estado.apps)), 50)
        r = migracion.reasignar(estado.apps, None, imprimir=False)
        self.assertTrue(r["eliminado"])
        self.assertFalse(Usuario.objects.filter(username="jguana").exists())
        self.t1.refresh_from_db()
        self.assertEqual(self.t1.solicitante, self.daniel)
        self.assertEqual(list(self.a1.encargados.all()), [self.daniel])
