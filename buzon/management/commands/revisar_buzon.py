"""Revisa el buzón del Coordinador TIC y deja en la plataforma los correos de clientes por atender.

Programar cada 10 minutos (cron en Plesk):
    python manage.py revisar_buzon

--simular  lee y muestra qué haría, sin guardar nada ni mover el punto de lectura.
--dias N   la primera vez (o si el buzón se renumera), revisa los correos de los últimos N días (3 por defecto).
"""
import imaplib
import socket
import ssl

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from buzon import imap
from buzon.models import EstadoBuzon
from buzon.procesar import procesar, procesar_enviado


class Command(BaseCommand):
    help = "Lee el buzón del Coordinador TIC (solo lectura) y crea avisos de los correos de clientes."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="No guarda nada; solo muestra qué haría.")
        parser.add_argument("--dias", type=int, default=3, help="Días hacia atrás en la primera revisión.")
        parser.add_argument("--dias-enviados", type=int, default=30,
                            help="Días hacia atrás la primera vez que se revisa la carpeta de enviados (propuestas).")

    def handle(self, *args, simular=False, dias=3, dias_enviados=30, **opciones):
        if not imap.configurado():
            self.stdout.write("El buzón no está configurado (BUZON_IMAP_HOST, BUZON_IMAP_USUARIO y BUZON_IMAP_CLAVE "
                              "en el .env). No se revisó nada.")
            return
        estado, _ = EstadoBuzon.objects.get_or_create(carpeta=imap.configuracion()["carpeta"])
        try:
            conexion, carpeta = imap.conectar()
        except (imaplib.IMAP4.error, OSError, ssl.SSLError, socket.timeout) as e:
            self._error(estado, f"No se pudo entrar al buzón: {e}", simular)
            return
        enviados = None
        try:
            validez, mensajes = imap.leer_nuevos(conexion, carpeta, estado.uidvalidity, estado.ultimo_uid, max(1, dias))
            enviados = self._leer_enviados(conexion, dias_enviados)
        except (imaplib.IMAP4.error, OSError, ssl.SSLError, socket.timeout) as e:
            self._error(estado, f"No se pudo leer la carpeta {carpeta}: {e}", simular)
            return
        finally:
            try:
                conexion.logout()
            except Exception:  # noqa: BLE001
                pass
        cuenta = {}
        for uid, crudo in mensajes:
            if simular:
                with transaction.atomic():
                    resultado = procesar(crudo)
                    transaction.set_rollback(True)
            else:
                resultado = procesar(crudo)
                estado.uidvalidity, estado.ultimo_uid = validez, uid
                estado.save(update_fields=["uidvalidity", "ultimo_uid"])
            clave = resultado.motivo or resultado.accion
            cuenta[clave] = cuenta.get(clave, 0) + 1
            if resultado.correo and simular:
                self.stdout.write(f"  {resultado.accion}: {resultado.correo.remitente} · {resultado.correo.asunto} "
                                  f"({resultado.correo.get_clase_display()})")
            if resultado.reporte and simular:
                r = resultado.reporte
                self.stdout.write(f"  reporte de la central del {r.fecha:%d/%m/%Y}: {r.filas} fila(s), {r.nuevas} "
                                  f"novedad(es) nueva(s), {r.sin_sede} sin sede")
        if not simular:
            estado.uidvalidity = validez
            estado.revisado, estado.error = timezone.now(), ""
            estado.save(update_fields=["uidvalidity", "revisado", "error"])
        if enviados:
            estado_env, validez_env, mensajes_env = enviados
            propuestas = 0
            for uid, crudo in mensajes_env:
                if simular:
                    with transaction.atomic():
                        r = procesar_enviado(crudo, estado_env.carpeta)
                        transaction.set_rollback(True)
                else:
                    r = procesar_enviado(crudo, estado_env.carpeta)
                    estado_env.uidvalidity, estado_env.ultimo_uid = validez_env, uid
                    estado_env.save(update_fields=["uidvalidity", "ultimo_uid"])
                propuestas += r.accion == "propuesta"
            if not simular:
                estado_env.uidvalidity, estado_env.revisado, estado_env.error = validez_env, timezone.now(), ""
                estado_env.save(update_fields=["uidvalidity", "revisado", "error"])
            if propuestas:
                cuenta["propuesta enviada (carpeta de enviados)"] = propuestas
        resumen = ", ".join(f"{n} {k}" for k, n in sorted(cuenta.items())) or "nada nuevo"
        self.stdout.write(f"{'[simulación] ' if simular else ''}{len(mensajes)} correo(s) revisado(s): {resumen}.")
        # 26/12/2026: los correos cuyo pedido ya tiene ticket salen solos de «por revisar»
        from buzon.conciliar import conciliar
        hechos = conciliar(simular=simular)
        if hechos:
            self.stdout.write(f"{len(hechos)} correo(s) ya tenían ticket y se marcaron como gestionados.")

    def _leer_enviados(self, conexion, dias_enviados):
        """(estado, uidvalidity, mensajes) de la carpeta de enviados, o None si no hay o falla (no detiene lo demás)."""
        try:
            nombre = imap.carpeta_enviados(conexion)
            if not nombre:
                return None
            estado, _ = EstadoBuzon.objects.get_or_create(carpeta=nombre)
            validez, mensajes = imap.leer_nuevos(conexion, nombre, estado.uidvalidity, estado.ultimo_uid, max(1, dias_enviados))
            return estado, validez, mensajes
        except (imaplib.IMAP4.error, OSError, ssl.SSLError, socket.timeout) as e:
            self.stderr.write(f"No se pudo leer la carpeta de enviados: {e}")
            return None

    def _error(self, estado, texto, simular):
        if not simular:
            estado.revisado, estado.error = timezone.now(), texto[:1000]
            estado.save(update_fields=["revisado", "error"])
        self.stderr.write(texto)
