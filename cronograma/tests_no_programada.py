"""Visita no programada registrada desde el acta de SafetyTrack (24/12/2026)."""
from datetime import date, time
from io import BytesIO
from unittest import mock

from django.urls import reverse

from tickets.models import ActaSoporte, Ticket

from . import no_programada as np
from .models import Actividad
from .tests import BaseCronograma

DATOS = {
    "numero": 43115, "fecha": __import__("datetime").datetime(2026, 12, 22, 12, 21), "gestor": "ESPINOSA CALDERON JORGE ALBERTO",
    "ciudad": "Yopal Casanare", "cliente": "Grupo Del Llano Sa", "sede": "GRUPO LLANO MANARE", "actividad": "Soporte",
    "sistema": "CCTV", "diagnostico": "Se valida la información de los equipos instalados", "equipos": [],
    "resultado": "", "observaciones": "", "tecnico": "Alberto", "firmantes_tecnicos": [], "cargo_tecnico": "",
    "recibio": "Yurani", "cargo_recibio": "Analista 2", "copia_correo": "", "fotos_equipos": [], "firmas": {},
    "ubicacion": None, "fotos": [],
}


class NoProgramadaTests(BaseCronograma):
    def test_propuesta_reconoce_cliente_y_sede(self):
        with mock.patch("cronograma.no_programada.leer", return_value=dict(DATOS)):
            p = np.propuesta(BytesIO(b"x"))
        self.assertEqual(p["empresa"], self.emp)
        self.assertEqual(p["sede"], self.sede)
        self.assertEqual(p["fecha"], date(2026, 12, 22))
        self.assertEqual((p["inicio"], p["fin"]), (time(10, 0), time(12, 0)))
        self.assertIn(self.ticket, p["abiertos"])

    def test_registra_ticket_actividad_y_acta(self):
        def crear_falso(ticket, archivo, usuario):
            return ActaSoporte.objects.create(numero=43115, ticket=ticket, empresa=ticket.empresa,
                                              fecha=__import__("django.utils.timezone").utils.timezone.now()), []

        with mock.patch("cronograma.no_programada.leer", return_value=dict(DATOS)), \
                mock.patch("cronograma.no_programada.crear", side_effect=crear_falso):
            t, act, acta, avisos = np.registrar(
                BytesIO(b"x"), empresa=self.emp, sede=self.sede, categoria=self.cat, tipo_ticket=Ticket.Tipo.SOPORTE,
                tipo_actividad=Actividad.Tipo.SOPORTE, asunto="Soporte CCTV (visita no programada)",
                fecha=date(2026, 12, 22), inicio=time(10, 0), fin=time(12, 0), encargados=[self.tec], usuario=self.coord)
        self.assertNotEqual(t, self.ticket)
        self.assertEqual(t.estado, Ticket.Estado.VISITA_EJECUTADA)
        self.assertTrue(act.no_programada)
        self.assertFalse(act.en_rojo)
        self.assertEqual(list(act.encargados.all()), [self.tec])
        self.assertEqual(acta.ticket, t)

    def test_pagina(self):
        self.client.force_login(self.coord)
        self.assertContains(self.client.get(reverse("cronograma:no_programada")), "PDF del acta de SafetyTrack")
