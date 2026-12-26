"""Correos de clientes que ya están atendidos (26/12/2026).

Muchos correos quedan «por revisar» aunque su pedido ya tenga ticket: el ticket se creó a mano, desde la central de
monitoreo o desde otro correo del mismo hilo. Aquí se marcan solos como «Ya gestionado», ligados al ticket, cuando:

1. es una respuesta sobre un ticket («Re: [JNT-…]»): el mensaje se deja como nota interna en ese ticket;
2. el asunto o el mensaje nombran un radicado JNT-… que existe;
3. el correo nombra una sede del cliente y esa sede tiene un ticket creado desde una semana antes del primer
   mensaje (el que atendió ese pedido) o un ticket todavía abierto.

Lo que no cumpla nada de eso sigue por revisar. Se puede volver atrás desde el correo («Volver a por revisar»).
"""
import re
from datetime import timedelta

from django.db import transaction

RADICADO = re.compile(r"\bJNT-\d{4}-\d{6}\b", re.I)


def ticket_que_lo_atiende(correo):
    """(ticket, motivo) o (None, '')."""
    from tickets.models import Ticket

    from .clientes import sedes_en_texto

    if correo.ticket_id:
        return correo.ticket, f"respuesta sobre {correo.ticket.radicado}: el mensaje quedó como nota interna del ticket"
    texto = f"{correo.asunto}\n{correo.cuerpo}"
    for r in sorted({x.upper() for x in RADICADO.findall(texto)}):
        t = Ticket.objects.filter(radicado=r).first()
        if t:
            return t, f"el correo nombra el radicado {r}"
    empresas = [correo.empresa] if correo.empresa_id else list(correo.empresas.all())
    sedes = [s for s in sedes_en_texto(texto, 3) if not empresas or s.empresa in empresas]
    for sede in sedes:
        despues = (Ticket.objects.filter(sede=sede, creado__gte=correo.primer_recibido - timedelta(days=7))
                   .order_by("creado").first())
        if despues:
            return despues, f"la sede {sede.nombre} ya tiene el ticket {despues.radicado} ({despues.get_estado_display().lower()})"
        abierto = (Ticket.objects.filter(sede=sede).exclude(estado__in=Ticket.ESTADOS_FINALES)
                   .order_by("-creado").first())
        if abierto:
            return abierto, f"la sede {sede.nombre} tiene abierto el ticket {abierto.radicado} ({abierto.get_estado_display().lower()})"
    return None, ""


def conciliar(usuario=None, simular=False):
    """Marca como «Ya gestionado» los correos por revisar que ya tienen ticket. Devuelve [(correo, ticket, motivo)]."""
    from tickets.models import Seguimiento

    from .models import CorreoCliente

    hechos = []
    for c in (CorreoCliente.objects.filter(estado=CorreoCliente.Estado.NUEVO)
              .select_related("empresa", "ticket").prefetch_related("empresas")):
        ticket, motivo = ticket_que_lo_atiende(c)
        if ticket is None:
            continue
        hechos.append((c, ticket, motivo))
        if simular:
            continue
        with transaction.atomic():
            if c.ticket_id and c.cuerpo.strip():
                Seguimiento.objects.create(
                    ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.COMENTARIO, interno=True,
                    mensaje=(f"Correo de {c.remitente_nombre or c.remitente} ({c.recibido:%d/%m/%Y}): «{c.asunto}»\n\n"
                             f"{c.cuerpo.strip()[:3000]}"))
            c.gestionar(CorreoCliente.Estado.ATENDIDO, usuario, nota=f"Automático: {motivo}", ticket=ticket)
    return hechos
