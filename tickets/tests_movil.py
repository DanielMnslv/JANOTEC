from datetime import time, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Usuario
from cronograma.models import Actividad, ReporteHorasExtra, SolicitudViaticos
from inventario import servicios
from inventario.models import Activo, Lugar, MovimientoActivo
from inventario.tests import BaseInventario

from .models import ActaSoporte, Adjunto, InformeBorrador
from .tests import ActaBase, BaseTickets, E


class VisitasMovilesTests(BaseTickets):
    def test_historial_movil_respeta_el_alcance_del_tecnico(self):
        self.crear_ticket(asignado_a=self.agente, estado=E.AUTORIZADO)
        ahora = timezone.now()
        ActaSoporte.objects.create(numero=101, empresa=self.emp_b, tecnico=self.agente, fecha=ahora)
        ActaSoporte.objects.create(numero=102, empresa=self.emp_a, tecnico=self.agente2, fecha=ahora,
                                  diagnostico="Cámara revisada")
        ActaSoporte.objects.create(numero=103, empresa=self.emp_b, tecnico=self.agente2, fecha=ahora)
        self.client.force_login(self.agente)
        respuesta = self.client.get(reverse("movil_visitas"))
        self.assertEqual(respuesta.status_code, 200)
        actas = respuesta.json()["actas_recientes"]
        self.assertEqual([acta["numero"] for acta in actas], [102, 101])
        self.assertEqual(actas[0]["diagnostico"], "Cámara revisada")
        self.assertEqual(self.client.get(reverse("acta_pdf", args=[103])).status_code, 404)

    def test_viaticos_moviles_muestran_solo_los_propios_y_el_reintento_no_avisa_dos_veces(self):
        propio = self.crear_ticket(asignado_a=self.agente, estado=E.AUTORIZADO)
        ajeno = self.crear_ticket(asignado_a=self.agente2, estado=E.AUTORIZADO)
        SolicitudViaticos.objects.create(fecha=timezone.localdate(), destino="Otra sede", solicitada_por=self.agente2,
                                         para_tecnicos=True, transporte=True)
        url = reverse("movil_viaticos")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.agente)
        self.assertEqual(self.client.get(url).json()["viaticos"], [])
        datos = {
            "envio": str(uuid4()), "radicado": propio.radicado, "fecha": timezone.localdate().isoformat(),
            "destino": "Sede técnica", "para_tecnicos": True, "transporte": True,
        }
        self.assertEqual(self.client.post(url, {**datos, "radicado": ajeno.radicado},
                                          content_type="application/json").status_code, 404)
        self.assertEqual(self.client.post(url, {**datos, "transporte": False},
                                          content_type="application/json").status_code, 422)
        with patch("cronograma.viaticos.avisar") as avisar:
            with self.captureOnCommitCallbacks(execute=True):
                creada = self.client.post(url, datos, content_type="application/json")
                repetida = self.client.post(url, datos, content_type="application/json")
            self.assertEqual(creada.status_code, 200, creada.content)
            self.assertEqual(repetida.json(), creada.json())
            avisar.assert_called_once()
        solicitud = SolicitudViaticos.objects.get(envio_movil=datos["envio"])
        self.assertEqual((solicitud.ticket, solicitud.solicitada_por), (propio, self.agente))
        self.assertEqual(self.client.get(url).json()["viaticos"], [creada.json()])

    def test_login_con_csrf_permite_consultar_la_api_desde_la_app(self):
        cliente = Client(enforce_csrf_checks=True)
        ingreso = reverse("login")
        self.assertEqual(cliente.get(ingreso).status_code, 200)
        token = cliente.cookies["csrftoken"].value
        respuesta = cliente.post(ingreso, {
            "username": self.agente.username,
            "password": "Clave-segura-1",
            "csrfmiddlewaretoken": token,
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(cliente.get(reverse("movil_visitas")).status_code, 200)

    def test_sesion_y_acceso_restringido_al_rol_tecnico(self):
        url = reverse("movil_visitas")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.cli_a)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_tecnico_recibe_solo_sus_tickets_abiertos(self):
        visible = self.crear_ticket(asignado_a=self.agente, estado=E.AUTORIZADO)
        self.crear_ticket(asignado_a=self.agente2, estado=E.AUTORIZADO)
        self.crear_ticket(asignado_a=self.agente, estado=E.CERRADO)
        self.client.force_login(self.agente)
        respuesta = self.client.get(reverse("movil_visitas"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual([v["radicado"] for v in respuesta.json()["visitas"]], [visible.radicado])
        self.assertIn("no-store", respuesta["Cache-Control"])

    def test_cronograma_incluye_solo_las_actividades_asignadas_de_la_semana(self):
        hoy = timezone.localdate()
        lunes = hoy - timedelta(days=hoy.weekday())
        for fecha, tecnico, cliente in (
            (hoy, self.agente, "Principal"),
            (hoy, self.agente2, "Otro técnico"),
            (lunes - timedelta(days=1), self.agente, "Semana anterior"),
        ):
            actividad = Actividad.objects.create(
                fecha=fecha, cliente=cliente, actividad="Preparar equipos",
                hora_inicio=time(8), hora_fin=time(10), insumos="Cable",
            )
            actividad.encargados.add(tecnico)
        self.client.force_login(self.agente)
        respuesta = self.client.get(reverse("movil_visitas")).json()
        self.assertEqual(respuesta["hoy"], hoy.isoformat())
        self.assertEqual([a["cliente"] for a in respuesta["cronograma"]], ["Principal"])
        self.assertEqual(respuesta["cronograma"][0]["insumos"], "Cable")

    def test_horas_movil_registra_para_su_cuenta_y_no_duplica_un_reintento(self):
        url = reverse("movil_horas_extras")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.agente)
        ahora = timezone.localtime()
        salida = ahora - timedelta(hours=2)
        llegada = ahora - timedelta(hours=1)
        datos = {
            "envio": str(uuid4()), "cliente": "Sede de prueba", "rol": "bus",
            "fecha": salida.date().isoformat(), "hora_salida": salida.strftime("%H:%M"),
            "hora_llegada": llegada.strftime("%H:%M"), "motivo": "Sin conexión durante la visita.",
            "colaborador": str(self.agente2.pk),
        }
        invalido = self.client.post(url, {**datos, "motivo": "corto"}, content_type="application/json")
        self.assertEqual(invalido.status_code, 422)
        self.assertFalse(ReporteHorasExtra.objects.exists())
        registrado = self.client.post(url, datos, content_type="application/json")
        self.assertEqual(registrado.status_code, 200, registrado.content)
        self.assertEqual(self.client.post(url, datos, content_type="application/json").json(), registrado.json())
        reporte = ReporteHorasExtra.objects.get()
        self.assertEqual(reporte.colaborador, self.agente)
        self.assertTrue(reporte.salida_tardia and reporte.llegada_tardia)
        self.assertEqual(reporte.validacion, ReporteHorasExtra.Validacion.POR_VALIDAR)
        self.assertEqual(reporte.minutos, 60)
        self.client.force_login(self.agente2)
        self.assertEqual(self.client.get(url).json()["horas_extras"], [])
        self.assertEqual(self.client.post(url, datos, content_type="application/json").status_code, 409)

    @staticmethod
    def _foto():
        from io import BytesIO

        from PIL import Image

        archivo = BytesIO()
        Image.new("RGB", (8, 8), "green").save(archivo, "JPEG")
        return SimpleUploadedFile("foto.jpg", archivo.getvalue(), content_type="image/jpeg")

    def test_horas_en_el_momento_con_foto_y_ubicacion_quedan_verificadas(self):
        url = reverse("movil_horas_extras")
        self.client.force_login(self.agente)
        ahora = timezone.localtime()
        inicio = {"momento": "inicio", "envio": str(uuid4()), "capturado": ahora.isoformat(), "rol": "bus",
                  "cliente": "Sede de prueba", "lat": "2.9273", "lon": "-75.2819", "precision": "12"}
        self.assertEqual(self.client.post(url, inicio).status_code, 422)  # sin foto
        self.assertFalse(ReporteHorasExtra.objects.exists())
        creado = self.client.post(url, {**inicio, "foto": self._foto()})
        self.assertEqual(creado.status_code, 200, creado.content)
        self.assertTrue(creado.json()["abierto"])
        repetido = self.client.post(url, {**inicio, "foto": self._foto()})
        self.assertEqual(repetido.json()["id"], creado.json()["id"])
        self.assertEqual([h["envio"] for h in self.client.get(url).json()["horas_extras"]], [inicio["envio"]])
        fin = {**inicio, "momento": "fin", "lat": "2.93", "lon": "-75.28"}
        cerrado = self.client.post(url, {**fin, "foto": self._foto()})
        self.assertEqual(cerrado.status_code, 200, cerrado.content)
        self.assertEqual(self.client.post(url, {**fin, "foto": self._foto()}).json(), cerrado.json())
        reporte = ReporteHorasExtra.objects.get()
        self.assertEqual(reporte.validacion, ReporteHorasExtra.Validacion.VERIFICADO)
        self.assertFalse(reporte.salida_tardia or reporte.llegada_tardia)
        self.assertTrue(reporte.evidencia_salida and reporte.evidencia_llegada)
        self.assertEqual((reporte.registrado_por, reporte.cerrado_por), (self.agente, self.agente))
        self.assertEqual(reporte.precision_salida, 12)
        self.client.force_login(self.agente2)
        self.assertEqual(self.client.post(url, {**fin, "foto": self._foto()}).status_code, 409)

    def test_horas_tomadas_sin_senal_llegan_con_la_hora_del_celular_por_validar(self):
        url = reverse("movil_horas_extras")
        self.client.force_login(self.agente)
        ahora = timezone.localtime()
        inicio = {"momento": "inicio", "envio": str(uuid4()), "capturado": (ahora - timedelta(hours=3)).isoformat(),
                  "rol": "conductor", "cliente": "Sede rural", "foto": self._foto()}
        self.assertEqual(self.client.post(url, inicio).status_code, 200)
        fin = {"momento": "fin", "envio": inicio["envio"], "capturado": (ahora - timedelta(hours=1)).isoformat(),
               "foto": self._foto()}
        self.assertEqual(self.client.post(url, fin).status_code, 200)
        reporte = ReporteHorasExtra.objects.get()
        self.assertTrue(reporte.salida_tardia and reporte.llegada_tardia)
        self.assertIn("sin señal", reporte.motivo_salida)
        self.assertEqual(reporte.minutos, 120)
        self.assertEqual(reporte.validacion, ReporteHorasExtra.Validacion.POR_VALIDAR)
        adelantado = {**inicio, "envio": str(uuid4()), "capturado": (ahora + timedelta(hours=1)).isoformat(),
                      "foto": self._foto()}
        self.assertEqual(self.client.post(url, adelantado).status_code, 422)


class ActaMovilTests(ActaBase):
    def test_acta_sin_programar_catalogo_y_reintento(self):
        url = reverse("movil_acta_sin_programar")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.cli_a)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.agente)
        clientes = self.client.get(url).json()["clientes"]
        cliente = next(item for item in clientes if item["id"] == self.emp_a.pk)
        self.assertEqual([sede["id"] for sede in cliente["sedes"]], [self.sede_a.pk])
        envio = str(uuid4())
        headers = {"X-Janotec-Envio": envio, "X-Janotec-Usuario": str(self.agente.pk)}

        def enviar(sede):
            datos = {
                **self.datos_acta(), "empresa": self.emp_a.pk, "sede": sede.pk,
                "evidencias_proceso": SimpleUploadedFile("proceso.jpg", b"\xff\xd8\xff" + b"1" * 20,
                                                         content_type="image/jpeg"),
                "evidencias_resultado": SimpleUploadedFile("resultado.jpg", b"\xff\xd8\xff" + b"2" * 20,
                                                           content_type="image/jpeg"),
            }
            return self.client.post(url, datos, headers=headers)

        self.assertEqual(enviar(self.sede_b).status_code, 409)
        with patch("tickets.notificaciones.acta_registrada") as notificar:
            with self.captureOnCommitCallbacks(execute=True):
                respuesta = enviar(self.sede_a)
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                self.assertEqual(enviar(self.sede_a).json(), respuesta.json())
            notificar.assert_called_once()
        acta = ActaSoporte.objects.get(envio_campo=envio)
        self.assertIsNone(acta.ticket_id)
        self.assertEqual((acta.empresa, acta.sede, acta.tecnico), (self.emp_a, self.sede_a, self.agente))
        self.assertEqual(acta.firmas.count(), 2)
        self.assertEqual(acta.evidencias.count(), 2)
        self.assertEqual(acta.equipos.get().fotos.count(), 1)
        self.client.force_login(self.agente2)
        self.assertEqual(enviar(self.sede_a).status_code, 403)

    def test_registro_movil_con_evidencia_firmas_y_reintento(self):
        self.client.force_login(self.agente)
        agenda = self.client.get(reverse("movil_visitas")).json()
        visita = next(v for v in agenda["visitas"] if v["radicado"] == self.ticket.radicado)
        self.assertTrue(visita["version_acta"])
        self.assertEqual(agenda["usuario_id"], self.agente.pk)

        envio = str(uuid4())
        url = reverse("acta_nueva", args=[self.ticket.radicado])

        def enviar():
            datos = self.datos_acta()
            datos = {clave: valor for clave, valor in datos.items() if not clave.startswith("equipos-")}
            datos.update({
                "evidencias_resultado": SimpleUploadedFile("evidencia.jpg", b"\xff\xd8\xff" + b"0" * 20,
                                                          content_type="image/jpeg"),
            })
            for prefijo, equipo, propiedad in (
                ("equipos", "Domo", "cliente"), ("utilizados", "Cable", ""),
                ("retirados", "Sensor", "cliente"), ("requeridos", "Fuente", ""),
            ):
                datos.update({
                    f"{prefijo}-TOTAL_FORMS": "1",
                    f"{prefijo}-INITIAL_FORMS": "0",
                    f"{prefijo}-0-equipo": equipo,
                    f"{prefijo}-0-cantidad": "2",
                })
                if propiedad:
                    datos[f"{prefijo}-0-propiedad"] = propiedad
            return self.client.post(url, datos, headers={
                "X-Janotec-Usuario": str(agenda["usuario_id"]),
                "X-Janotec-Visita": visita["version_acta"],
                "X-Janotec-Envio": envio,
            })

        respuesta = enviar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(enviar().json(), respuesta.json())
        acta = ActaSoporte.objects.get(envio_campo=envio)
        self.assertEqual(acta.firmas.count(), 2)
        self.assertEqual(acta.evidencias.count(), 1)
        self.assertEqual(
            set(acta.equipos.values_list("clase", "equipo", "cantidad")),
            {("intervenido", "Domo", "2"), ("utilizado", "Cable", "2"),
             ("retirado", "Sensor", "2"), ("requerido", "Fuente", "2")},
        )


class InventarioMovilTests(BaseInventario):
    def test_inventario_propio_y_consumo_movil_sin_duplicar(self):
        self.entregar()
        Activo.objects.create(placa="OTRO-TECNICO", lugar=Lugar.TECNICO, tecnico=self.agente2)
        self.client.force_login(self.agente)
        agenda = self.client.get(reverse("movil_visitas")).json()
        self.assertEqual([a["id"] for a in agenda["inventario"]["activos"]], [self.camara.pk])
        self.assertEqual([(i["id"], i["saldo"]) for i in agenda["inventario"]["insumos"]],
                         [(self.cable.pk, "40")])
        visita = next(v for v in agenda["visitas"] if v["radicado"] == self.ticket.radicado)
        url = reverse("acta_nueva", args=[self.ticket.radicado])
        headers = {
            "X-Janotec-Envio": str(uuid4()),
            "X-Janotec-Usuario": str(self.agente.pk),
            "X-Janotec-Visita": visita["version_acta"],
        }

        def enviar(cantidad):
            return self.client.post(url, self.datos_acta(
                usar_activo=[self.camara.pk], **{f"usar_insumo_{self.cable.pk}": cantidad},
            ), headers=headers)

        self.assertEqual(enviar("41").status_code, 422)
        self.assertEqual(servicios.disponible_en(self.cable, Lugar.TECNICO, self.agente), 40)
        respuesta = enviar("25")
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(enviar("25").json(), respuesta.json())
        self.assertEqual(servicios.disponible_en(self.cable, Lugar.TECNICO, self.agente), 15)
        self.assertEqual(self.camara.movimientos.filter(tipo=MovimientoActivo.Tipo.INSTALACION).count(), 1)


class InformeMovilTests(ActaBase):
    def test_consulta_movil_solo_descarga_el_pdf_aprobado_de_la_version_solicitada(self):
        self.ticket.estado = E.INFORME
        self.ticket.save(update_fields=["estado"])
        informe = InformeBorrador.objects.create(
            ticket=self.ticket, destinatario="Empresa", asunto="Visita técnica",
            introduccion="Revisión.", actividades="Se revisó la sede.", conclusiones="Verificado.",
            estado=InformeBorrador.Estado.APROBADO,
        )
        contenido = b"%PDF-1.4\nDocumento aprobado"
        informe.archivo.save("aprobado.pdf", ContentFile(contenido))
        url = reverse("movil_informe_pdf", args=[self.ticket.radicado])
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.agente2)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.agente)
        report = self.client.get(reverse("movil_informe", args=[self.ticket.radicado])).json()
        self.assertTrue(report["pdf_aprobado"])
        self.assertEqual(self.client.get(url, {"version": "anterior"}).status_code, 409)
        respuesta = self.client.get(url, {"version": report["version"]})
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertEqual(b"".join(respuesta.streaming_content), contenido)
        respuesta.close()

    def test_traslado_movil_pasa_pdf_y_tabla_aprobada_sin_repetir_la_propuesta(self):
        self.ticket.estado = E.INFORME
        self.ticket.save(update_fields=["estado"])
        informe = InformeBorrador.objects.create(
            ticket=self.ticket, destinatario="Empresa", asunto="Propuesta técnica",
            introduccion="Revisión.", actividades="Se revisó la sede.", conclusiones="Requiere cambio.",
            estado=InformeBorrador.Estado.APROBADO,
        )
        informe.archivo.save("aprobado.pdf", ContentFile(b"%PDF-1.4"))
        self.client.force_login(self.agente)
        url = reverse("movil_informe", args=[self.ticket.radicado])
        consulta = self.client.get(url).json()
        payload = {"accion": "pasar_administrativa", "version": consulta["version"], "motivo": "Nota operativa interna."}
        self.assertFalse(consulta["puede_pasar_administrativa"])
        self.assertEqual(self.client.post(url, payload, content_type="application/json").status_code, 422)
        self.assertFalse(Adjunto.objects.filter(ticket=self.ticket, es_informe=True).exists())

        informe.suministros = "2 Cámara IP | DS-1 | Hikvision"
        informe.servicios = "1 Instalación"
        informe.save()
        consulta = self.client.get(url).json()
        self.assertTrue(consulta["puede_pasar_administrativa"])
        payload["version"] = consulta["version"]
        with patch("comercial.servicios.notif._enviar") as notificar:
            with self.captureOnCommitCallbacks(execute=True):
                traslado = self.client.post(url, payload, content_type="application/json")
                repetido = self.client.post(url, payload, content_type="application/json")
            self.assertEqual(traslado.status_code, 200, traslado.content)
            self.assertTrue(traslado.json()["pasado_administrativa"])
            self.assertIn(repetido.status_code, (404, 409))
            notificar.assert_called_once()
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.area, "comercial")
        ficha = self.ticket.ficha
        self.assertEqual(ficha.etapa, ficha.Etapa.ELABORANDO)
        self.assertEqual(ficha.informe.servicios, "1 Instalación")
        self.assertEqual(ficha.informe.materiales, "2 Cámara IP DS-1 Hikvision")
        adjunto = Adjunto.objects.get(ticket=self.ticket, es_informe=True)
        self.assertTrue(adjunto.seguimiento.interno)
        self.assertFalse(self.ticket.seguimientos.filter(interno=False, mensaje__contains="operativa interna").exists())

    def test_entrega_movil_adjunta_pdf_aprobado_y_no_repite_notificacion(self):
        self.ticket.estado = E.INFORME
        self.ticket.save(update_fields=["estado"])
        informe = InformeBorrador.objects.create(
            ticket=self.ticket, destinatario="Empresa de prueba", asunto="Visita técnica",
            introduccion="Revisión.", actividades="Se revisó una cámara.", conclusiones="Quedó operativa.",
            estado=InformeBorrador.Estado.APROBADO,
        )
        informe.archivo.save("aprobado.pdf", ContentFile(b"%PDF-1.4"))
        url = reverse("movil_informe", args=[self.ticket.radicado])
        self.client.force_login(self.agente)
        consulta = self.client.get(url).json()
        self.assertTrue(consulta["puede_entregar_cliente"])
        payload = {"accion": "entregar_cliente", "version": consulta["version"], "motivo": "Informe de la visita."}
        self.assertEqual(self.client.post(url, {**payload, "version": "anterior"}, content_type="application/json").status_code, 409)
        self.assertFalse(Adjunto.objects.filter(ticket=self.ticket, es_informe=True).exists())
        with patch("tickets.notificaciones.actualizacion_para_cliente") as notificar:
            with self.captureOnCommitCallbacks(execute=True):
                entrega = self.client.post(url, payload, content_type="application/json")
                repetida = self.client.post(url, payload, content_type="application/json")
            self.assertEqual(entrega.status_code, 200, entrega.content)
            self.assertTrue(entrega.json()["entregado_cliente"])
            self.assertEqual(repetida.status_code, 409)
            notificar.assert_called_once()
        adjunto = Adjunto.objects.get(ticket=self.ticket, es_informe=True)
        with adjunto.archivo.open("rb") as documento:
            self.assertEqual(documento.read(), b"%PDF-1.4")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.estado, E.VISITA_EJECUTADA)

    def test_direccion_devuelve_y_aprueba_la_version_en_revision(self):
        self.ticket.estado = E.INFORME
        self.ticket.save(update_fields=["estado"])
        informe = InformeBorrador.objects.create(
            ticket=self.ticket, destinatario="Empresa de prueba", asunto="Visita técnica",
            introduccion="Revisión.", actividades="Se revisó una cámara.", conclusiones="Quedó operativa.",
            estado=InformeBorrador.Estado.REVISION,
        )
        url = reverse("movil_informe", args=[self.ticket.radicado])

        def decidir(accion, version, motivo=""):
            return self.client.post(url, {"accion": accion, "version": version, "motivo": motivo},
                                    content_type="application/json")

        self.client.force_login(self.supervisor)
        consulta = self.client.get(url).json()
        self.assertFalse(consulta["puede_decidir_revision"])
        self.assertEqual(decidir("aprobar", consulta["version"]).status_code, 403)

        direccion = Usuario.objects.create_user("direccion-movil", rol="direccion")
        self.client.force_login(direccion)
        consulta = self.client.get(url).json()
        self.assertTrue(consulta["puede_decidir_revision"])
        self.assertEqual(decidir("aprobar", "version-antigua").status_code, 409)
        self.assertEqual(decidir("devolver", consulta["version"], "No").status_code, 422)
        with patch("tickets.notificaciones.informe_revisado") as notificar:
            with self.captureOnCommitCallbacks(execute=True):
                devolucion = decidir("devolver", consulta["version"], "Aclara el diagnóstico.")
                repetida = decidir("devolver", consulta["version"], "Aclara el diagnóstico.")
            self.assertEqual(devolucion.status_code, 200, devolucion.content)
            self.assertTrue(devolucion.json()["editable"])
            self.assertEqual(repetida.status_code, 409)
            notificar.assert_called_once()
            self.assertFalse(notificar.call_args.kwargs["aprobado"])

        informe.refresh_from_db()
        informe.estado = InformeBorrador.Estado.REVISION
        informe.save()
        version = self.client.get(url).json()["version"]
        with patch("tickets.informe.pdf", return_value=("aprobado.pdf", b"%PDF-1.4")) as generar_pdf, \
             patch("tickets.notificaciones.informe_revisado") as notificar:
            with self.captureOnCommitCallbacks(execute=True):
                aprobacion = decidir("aprobar", version)
                repetida = decidir("aprobar", version)
            self.assertEqual(aprobacion.status_code, 200, aprobacion.content)
            self.assertFalse(aprobacion.json()["editable"])
            self.assertEqual(repetida.status_code, 409)
            generar_pdf.assert_called_once()
            notificar.assert_called_once()
            self.assertTrue(notificar.call_args.kwargs["aprobado"])
        informe.refresh_from_db()
        self.assertEqual(informe.aprobado_por, direccion)
        self.assertTrue(informe.archivo)

    def test_solo_coordinacion_envia_a_revision_y_el_reintento_no_notifica_dos_veces(self):
        url = reverse("movil_informe", args=[self.ticket.radicado])
        self.ticket.estado = E.INFORME
        self.ticket.save(update_fields=["estado"])
        borrador = InformeBorrador.objects.create(
            ticket=self.ticket, destinatario="Empresa de prueba", asunto="Visita técnica",
            introduccion="Revisión.", actividades="Se revisó una cámara.", conclusiones="Quedó operativa.",
        )
        self.client.force_login(self.agente)
        informe = self.client.get(url).json()
        self.assertFalse(informe["puede_enviar_revision"])
        payload = {"version": informe["version"], "campos": informe["campos"], "accion": "enviar_revision"}
        self.assertEqual(self.client.post(url, payload, content_type="application/json").status_code, 403)

        self.client.force_login(self.supervisor)
        self.assertTrue(self.client.get(url).json()["puede_enviar_revision"])
        with patch("tickets.notificaciones.informe_para_aprobar") as notificar:
            with self.captureOnCommitCallbacks(execute=True):
                respuesta = self.client.post(url, payload, content_type="application/json")
                repetida = self.client.post(url, payload, content_type="application/json")
            self.assertEqual(respuesta.status_code, 200, respuesta.content)
            self.assertEqual(repetida.json(), respuesta.json())
            self.assertFalse(respuesta.json()["editable"])
            notificar.assert_called_once()
        borrador.refresh_from_db()
        self.assertTrue(borrador.en_revision)
        self.assertEqual(self.ticket.seguimientos.filter(mensaje__contains="Envió el informe técnico").count(), 1)

    def test_guardado_repetible_y_proteccion_de_cambios_en_la_web(self):
        self.client.force_login(self.agente)
        self.client.post(reverse("acta_nueva", args=[self.ticket.radicado]), self.datos_acta())
        self.ticket.estado = E.INFORME
        self.ticket.save(update_fields=["estado"])
        agenda = self.client.get(reverse("movil_visitas")).json()
        visita = next(v for v in agenda["visitas"] if v["radicado"] == self.ticket.radicado)
        informe = visita["informe"]
        self.assertTrue(informe["editable"])
        payload = {
            "version": informe["version"],
            "campos": {
                "destinatario": "Empresa de prueba", "asunto": "Visita técnica", "introduccion": "Revisión.",
                "actividades": "Se revisó una cámara.", "conclusiones": "Quedó operativa.",
            },
        }
        url = informe["ruta"]
        first = self.client.post(url, payload, content_type="application/json")
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(self.client.post(url, payload, content_type="application/json").status_code, 200)
        borrador = InformeBorrador.objects.get(ticket=self.ticket)

        borrador.conclusiones = "Actualizado desde la web."
        borrador.save()
        self.assertEqual(self.client.post(url, payload, content_type="application/json").status_code, 409)
        borrador.refresh_from_db()
        self.assertEqual(borrador.conclusiones, "Actualizado desde la web.")

        borrador.estado = InformeBorrador.Estado.REVISION
        borrador.save()
        self.assertFalse(self.client.get(url).json()["editable"])
        self.assertEqual(self.client.post(url, payload, content_type="application/json").status_code, 409)

        self.client.force_login(self.agente2)
        self.assertEqual(self.client.get(url).status_code, 404)
