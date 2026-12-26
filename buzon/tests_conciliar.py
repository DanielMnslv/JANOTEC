"""Correos por revisar que ya tienen ticket salen solos (26/12/2026)."""
from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts.models import Empresa, Sede, Usuario
from tickets.models import Categoria, Seguimiento, Ticket

from .conciliar import conciliar
from .models import CorreoCliente as C


class ConciliarTests(TestCase):
    def setUp(self):
        self.llano = Empresa.objects.create(razon_social="GASES DEL LLANO S.A. EMPRESA DE SERVICIOS PUBLICOS BIC", nit="1")
        self.cusiana = Empresa.objects.create(razon_social="GASES DEL CUSIANA S.A.S.", nit="2")
        self.yopo = Sede.objects.create(empresa=self.llano, nombre="EDS El Yopo", ciudad="Yopal")
        self.aguazul = Sede.objects.create(empresa=self.cusiana, nombre="Aguazul", ciudad="Aguazul")
        self.chipaque = Sede.objects.create(empresa=self.llano, nombre="Chipaque", ciudad="Chipaque")
        u = Usuario.objects.create_user("c", "c@janotec.app", "Clave-123-x", rol="supervisor")
        cat = Categoria.objects.create(nombre="CCTV")
        hace = timezone.now() - timedelta(days=9)
        self.t_yopo = Ticket.objects.create(empresa=self.llano, sede=self.yopo, solicitante=u, categoria=cat, asunto="Cámara", descripcion="x")
        Ticket.objects.filter(pk=self.t_yopo.pk).update(creado=hace + timedelta(days=1))
        self.t_viejo = Ticket.objects.create(empresa=self.llano, sede=self.chipaque, solicitante=u, categoria=cat,
                                             asunto="Alarma", descripcion="x", estado=Ticket.Estado.CERRADO)
        Ticket.objects.filter(pk=self.t_viejo.pk).update(creado=hace - timedelta(days=60))

        def correo(asunto, cuerpo="", ticket=None, clase=C.Clase.SERVICIO):
            c = C.objects.create(hilo=asunto, remitente="fcurrea@grupodellano.com", asunto=asunto, cuerpo=cuerpo,
                                 primer_recibido=hace, recibido=hace, ticket=ticket, clase=clase)
            c.empresas.set([self.llano, self.cusiana])
            return c
        self.c_yopo = correo("Re: Solicitud apoyo a revisión de Camara de seguridad Eds El Yopo.")
        self.c_resp = correo("Re: [JNT] Autorización de ingreso", "Autorizado el ingreso del técnico.", ticket=self.t_yopo,
                             clase=C.Clase.RESPUESTA)
        self.c_chip = correo("Re: Novedad alarma Chipaque")  # solo un ticket viejo y cerrado: sigue por revisar
        self.c_nada = correo("Re: SOLICITUD REVISIÓN ALARMAS JANO - PER")

    def test_marca_solo_los_que_ya_tienen_ticket(self):
        hechos = conciliar(simular=True)
        self.assertEqual({c.pk for c, _, _ in hechos}, {self.c_yopo.pk, self.c_resp.pk})
        self.assertEqual(C.objects.filter(estado=C.Estado.NUEVO).count(), 4)  # simular no cambia nada
        call_command("conciliar_correos", stdout=open("/dev/null", "w"))
        for c in (self.c_yopo, self.c_resp, self.c_chip, self.c_nada):
            c.refresh_from_db()
        self.assertEqual((self.c_yopo.estado, self.c_yopo.ticket), (C.Estado.ATENDIDO, self.t_yopo))
        self.assertIn("El Yopo", self.c_yopo.nota)
        self.assertEqual(self.c_resp.estado, C.Estado.ATENDIDO)
        self.assertTrue(Seguimiento.objects.filter(ticket=self.t_yopo, interno=True, mensaje__contains="Autorizado").exists())
        self.assertEqual((self.c_chip.estado, self.c_nada.estado), (C.Estado.NUEVO, C.Estado.NUEVO))
