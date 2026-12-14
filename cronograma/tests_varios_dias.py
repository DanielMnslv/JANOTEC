"""10/12/2026: una visita que dura varios días (lunes y martes; viernes y sábado) se ve en cada uno de sus días."""
from datetime import timedelta

from django.urls import reverse

from . import herramientas, servicios
from .models import Actividad, EnlaceCronograma
from .tests import BaseCronograma, proximo


class VariosDiasTests(BaseCronograma):
    def setUp(self):
        super().setUp()
        self.lunes = proximo(0)
        self.martes = self.lunes + timedelta(days=1)

    def programar_dos_dias(self, **extra):
        return self.programar(self.lunes, fecha_hasta=self.martes.isoformat(), **extra)

    def test_se_ve_en_los_dos_dias_del_tablero_y_la_tabla(self):
        self.programar_dos_dias()
        a = Actividad.objects.get()
        self.assertEqual(a.fecha_hasta, self.martes)
        self.assertEqual((a.total_dias, a.varios_dias), (2, True))
        r = self.client.get(reverse("cronograma:semana") + f"?d={self.lunes:%Y-%m-%d}&vista=tablero")
        self.assertEqual(r.context["total"], 1)  # una sola actividad…
        dias = {d["fecha"]: d["actividades"] for d in r.context["dias"]}
        self.assertEqual([x.pk for x in dias[self.lunes]], [a.pk])
        self.assertEqual([x.pk for x in dias[self.martes]], [a.pk])  # …que también aparece el martes
        self.assertTrue(dias[self.martes][0].continuacion)
        self.assertContains(r, "Día 2 de 2")
        r = self.client.get(reverse("cronograma:semana") + f"?d={self.lunes:%Y-%m-%d}")
        self.assertContains(r, "Día 1 de 2")
        self.assertContains(r, "Día 2 de 2")

    def test_visor_compartido_y_pdf(self):
        self.programar_dos_dias()
        enlace = EnlaceCronograma.objects.create(creado_por=self.coord)
        r = self.client.get(reverse("cronograma:compartido", args=[enlace.token]) + f"?d={self.lunes:%Y-%m-%d}")
        self.assertEqual(len(r.context["actividades"]), 2)
        self.assertContains(r, "Día 2 de 2")
        nombre, contenido = herramientas.pdf_semana(self.lunes)
        self.assertTrue(contenido.startswith(b"%PDF"))

    def test_la_que_cruza_de_semana_se_ve_en_la_siguiente(self):
        domingo = self.lunes - timedelta(days=1)
        viernes = self.lunes - timedelta(days=3)
        self.programar(viernes, fecha_hasta=self.lunes.isoformat())
        a = Actividad.objects.get()
        self.assertEqual(a.total_dias, 4)
        r = self.client.get(reverse("cronograma:semana") + f"?d={self.lunes:%Y-%m-%d}&vista=tablero")
        dias = {d["fecha"]: d["actividades"] for d in r.context["dias"]}
        self.assertEqual(dias[self.lunes][0].dia_numero, 4)
        self.assertTrue(domingo)

    def test_validaciones_y_un_solo_dia(self):
        r = self.programar(self.martes, fecha_hasta=self.lunes.isoformat())
        self.assertContains(r, "no puede ser antes del primero")
        self.assertFalse(Actividad.objects.exists())
        self.programar(self.lunes, fecha_hasta=self.lunes.isoformat())
        self.assertIsNone(Actividad.objects.get().fecha_hasta)

    def test_texto_cuando_y_vehiculo_por_defecto_todos_los_dias(self):
        self.programar_dos_dias(vehiculo="on", vehiculo_placa="JSN758", vehiculo_conductor=self.tec2.pk,
                                vehiculo_hora_salida="07:00")
        a = Actividad.objects.get()
        self.assertEqual(a.vehiculo_hasta, self.martes)
        texto = servicios.cuando(a)
        self.assertIn(" al martes", texto)
        self.assertIn("cada día", texto)

    def test_mover_corre_todos_los_dias(self):
        self.programar_dos_dias()
        a = Actividad.objects.get()
        jueves = self.lunes + timedelta(days=3)
        self.client.post(reverse("cronograma:mover", args=[a.pk]), {"fecha": jueves.isoformat()},
                         content_type="application/json")
        a.refresh_from_db()
        self.assertEqual((a.fecha, a.fecha_hasta), (jueves, jueves + timedelta(days=1)))

    def test_el_cliente_que_no_puede_el_segundo_dia_queda_en_rojo(self):
        # El cliente no puede los viernes en la tarde: visita de jueves a viernes en la tarde
        jueves = self.lunes + timedelta(days=3)
        self.programar(jueves, inicio="14:00", fin="17:00", fecha_hasta=(jueves + timedelta(days=1)).isoformat())
        self.assertTrue(Actividad.objects.get().choque)


class SstDosBuzonesTests(BaseCronograma):
    """10/12/2026: Pedro Martínez recibe las solicitudes HSE en p.martinez@ y en sst@janotec.app."""

    def test_la_solicitud_sst_llega_a_los_dos_correos(self):
        from django.core import mail

        from .models import Contacto

        Contacto.objects.create(nombre="Pedro", email="p.martinez@seguridadjano.com", tipo=Contacto.Tipo.SST)
        Contacto.objects.create(nombre="Pedro", email="sst@janotec.app", tipo=Contacto.Tipo.SST)
        self.programar(proximo(1), sst="on", sst_persona="Pedro", sst_trabajo="alturas")
        a = Actividad.objects.get()
        mail.outbox.clear()
        servicios.avisar_sst(a)
        hse = [m for m in mail.outbox if "acompañamiento HSE" in m.subject]
        self.assertEqual(len(hse), 1)
        self.assertEqual(sorted(hse[0].to), ["p.martinez@seguridadjano.com", "sst@janotec.app"])
        a.refresh_from_db()
        self.assertIsNotNone(a.sst_enviada)


class QuienApruebaElIngresoTests(BaseCronograma):
    """11/12/2026: en Gases del Llano, Gases del Cusiana y Bioagrícola el ingreso lo aprueba Fernando Currea:
    va en «Notificar a» al programar y, si alguien lo quitó, igual recibe la autorización."""

    def test_aprobador_al_programar_y_al_enviar(self):
        from django.core import mail

        from accounts.models import Usuario

        from .models import Actividad

        empresa = self.ticket.empresa
        empresa.aprueban_ingreso = "fcurrea@grupodellano.com"
        empresa.save()
        self.assertEqual(Actividad.valores_desde_ticket(self.ticket)["notificar_a"].split(" ; ")[0], "fcurrea@grupodellano.com")
        self.programar(proximo(1))
        a = Actividad.objects.get()
        a.notificar_a = "otro@cliente.co"
        a.save()
        mail.outbox.clear()
        servicios.enviar_autorizacion(a, Usuario.objects.filter(rol="supervisor").first())
        correo = next(m for m in mail.outbox if "Autorización de ingreso" in m.subject)
        self.assertEqual(correo.to, ["fcurrea@grupodellano.com"])
        self.assertIn("otro@cliente.co", correo.cc)
        a.refresh_from_db()
        self.assertTrue(a.notificar_a.startswith("fcurrea@grupodellano.com"))


class ContactoUnaVezTests(BaseCronograma):
    def test_persona_con_dos_correos_sale_una_vez(self):
        from django.urls import reverse

        from .models import Contacto

        Contacto.objects.create(nombre="Pedro Martínez · SST", email="p.martinez@seguridadjano.com", tipo=Contacto.Tipo.SST)
        Contacto.objects.create(nombre="Pedro Martínez · SST", email="sst@janotec.app", tipo=Contacto.Tipo.SST)
        self.client.force_login(self.coord)
        r = self.client.get(reverse("cronograma:semana"), follow=True)
        self.assertContains(r, "+ Pedro Martínez · SST", count=1)
        self.assertContains(r, 'data-email="p.martinez@seguridadjano.com ; sst@janotec.app"')


class ViaticosSstTodoElDiaTests(BaseCronograma):
    """14/12/2026: si SST acompaña todo el día (o dos días), la actividad lleva viáticos SST; y la solicitud de una
    visita de varios días le dice a financiera cuántos días son."""

    def test_sst_dia_completo_exige_viaticos_sst(self):
        r = self.programar(proximo(1), sst="on", sst_persona="Pedro", sst_trabajo="alturas", sst_duracion="día completo")
        self.assertContains(r, "Viáticos SST / SGI")
        self.assertFalse(Actividad.objects.exists())
        self.programar(proximo(1), sst="on", sst_persona="Pedro", sst_trabajo="alturas", sst_duracion="día completo",
                       via_sst="on", via_alimentacion="on")
        self.assertTrue(Actividad.objects.get().solicitud_viaticos.para_sst)

    def test_medio_dia_no_exige(self):
        self.programar(proximo(1), sst="on", sst_persona="Pedro", sst_trabajo="alturas", sst_duracion="medio día")
        self.assertTrue(Actividad.objects.exists())

    def test_financiera_ve_los_dias_de_la_visita(self):
        from django.core import mail

        lunes = proximo(0)
        mail.outbox.clear()
        self.programar(lunes, fecha_hasta=(lunes + timedelta(days=1)).isoformat(), via_tecnicos="on", via_alimentacion="on")
        s = Actividad.objects.get().solicitud_viaticos
        self.assertIn("(2 días)", s.dias_texto)
        self.assertTrue(any("(2 días)" in m.body for m in mail.outbox if "viáticos" in m.subject.lower()))


class SstAlProgramarTests(BaseCronograma):
    """14/12/2026: la solicitud SST sale al programar (no espera a que el cliente acepte la autorización)."""

    def test_sst_sale_al_programar_y_no_se_repite_al_aceptar(self):
        from django.core import mail

        from .models import Contacto

        Contacto.objects.create(nombre="Pedro", email="p.martinez@seguridadjano.com", tipo=Contacto.Tipo.SST)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.programar(proximo(1), sst="on", sst_persona="Pedro", sst_trabajo="alturas")
        hse = [m for m in mail.outbox if "acompañamiento HSE" in m.subject]
        self.assertEqual(len(hse), 1)
        a = Actividad.objects.get()
        self.assertIsNotNone(a.sst_enviada)
        mail.outbox.clear()
        servicios.responder_autorizacion(a, True, correo="cliente@x.co")
        self.assertFalse([m for m in mail.outbox if "acompañamiento HSE" in m.subject])


class RespuestaPorCorreoTests(BaseCronograma):
    """14/12/2026: el cliente aprobó respondiendo el correo: coordinación lo registra y queda como aceptada."""

    def test_registrar_aceptacion_por_correo(self):
        from django.urls import reverse

        self.programar(proximo(1))
        a = Actividad.objects.get()
        Actividad.objects.filter(pk=a.pk).update(autorizacion="enviada")
        self.client.force_login(self.coord)
        r = self.client.post(reverse("cronograma:respuesta_cliente", args=[a.pk]),
                             {"respuesta": "aceptada", "nombre": "Fernando Currea", "correo": "", "medio": "correo"})
        self.assertEqual(r.status_code, 302)
        a.refresh_from_db()
        self.assertEqual(a.autorizacion, "aceptada")
        self.assertIn("Fernando Currea (por correo", a.respondio_nombre)


class HorarioConfirmadoTests(BaseCronograma):
    """14/12/2026: el cliente acordó el día aunque su ficha diga que no puede: no va en rojo."""

    def test_confirmado_no_queda_en_rojo(self):
        jueves = proximo(3)
        self.programar(jueves, inicio="14:00", fin="17:00")  # el cliente no puede los viernes en la tarde? usamos el choque real
        a = Actividad.objects.get()
        a.choque = "El cliente indicó que el jueves no puede atender en todo el día."
        a.save()
        self.assertTrue(a.en_rojo)
        a.horario_confirmado = True
        a.calcular_choque()
        a.save()
        self.assertFalse(a.en_rojo)
