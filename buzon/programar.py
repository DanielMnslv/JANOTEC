"""La lista de lo que hay que programar, sin repetir (18/12/2026).

Junta en una sola lista lo que hoy llega por tres caminos:

* correos de clientes por revisar que piden un servicio o una cotización (``CorreoCliente``);
* fallas de la central de monitoreo que aún no tienen ticket (``NovedadMonitoreo``);
* tickets técnicos recepcionados o pendientes de nueva visita que todavía no están en el cronograma.

Lo que es de la misma sede se junta en un solo renglón: si el cliente escribió por correo y la central reporta la
misma sede, el coordinador ve un renglón que dice que lo reportan los dos, no dos avisos. Un correo se junta con una
sede cuando menciona su nombre o su abonado, cuando la empresa tiene una sola sede activa o cuando habla del ticket
de esa sede. Lo que no se puede ubicar queda en su propio renglón.

La usan el asistente del coordinador (alerta y correo diario con ``resumen_diario``), «Mi día» y el menú, para que
una misma falla no se avise dos veces. Nada aquí cambia datos.
"""
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import DatabaseError
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .models import CorreoCliente, NovedadMonitoreo
from .monitoreo import VACIAS, normalizar

C = CorreoCliente.Clase
# Palabras de un nombre de sede que no bastan para reconocerla en un correo
GENERICAS = VACIAS | {"principal", "oficina", "oficinas", "bodega", "planta", "punto", "centro", "norte", "sur",
                      "oriente", "occidente", "calle", "carrera", "edificio", "torre", "piso", "local", "estacion"}


def proximo_lunes(hoy=None):
    hoy = hoy or timezone.localdate()
    return hoy + timedelta(days=7 - hoy.weekday())


@dataclass
class PorProgramar:
    """Un renglón de la lista: una sede (o un cliente o una cuenta sin sede) con todo lo que se le debe atender."""
    clave: str
    empresa: object = None
    sede: object = None
    cuenta: str = ""
    ticket: object = None
    correos: list = field(default_factory=list)
    novedades: list = field(default_factory=list)

    @property
    def lugar(self):
        if self.sede:
            return f"{self.sede.empresa} · {self.sede.nombre}"
        if self.empresa:
            return str(self.empresa)
        if self.correos:
            c = self.correos[0]
            return c.cliente if (c.empresa_id or c.empresas.exists()) else (c.remitente_nombre or c.remitente)
        return self.cuenta or "Sin identificar"

    @property
    def desde(self):
        fechas = [n.primera_fecha for n in self.novedades]
        fechas += [timezone.localtime(c.primer_recibido).date() for c in self.correos]
        if self.ticket:
            fechas.append(timezone.localtime(self.ticket.creado).date())
        return min(fechas) if fechas else timezone.localdate()

    @property
    def fuentes(self):
        """Quién lo reporta, en palabras: «el cliente por correo y la central de monitoreo»."""
        partes = []
        if self.correos:
            partes.append("el cliente por correo" if len(self.correos) == 1 else f"el cliente en {len(self.correos)} correos")
        if self.novedades:
            partes.append("la central de monitoreo")
        if self.ticket and not partes:
            partes.append("el ticket")
        return " y ".join(partes)

    @property
    def reportado_dos_veces(self):
        return bool(self.correos and self.novedades)

    @property
    def que(self):
        """Lo que se debe atender, corto: las fallas de la central y el asunto de los correos y del ticket."""
        partes = []
        if self.ticket:
            partes.append(self.ticket.asunto)
        partes += [n.observacion for n in self.novedades]
        partes += [f"«{c.asunto}»" if c.asunto else "correo sin asunto" for c in self.correos]
        vistos, unicas = set(), []
        for p in partes:
            clave = normalizar(p)
            if clave and clave not in vistos:
                vistos.add(clave)
                unicas.append(" ".join(p.split()))
        return "; ".join(unicas)

    @property
    def dias(self):
        return max([n.veces for n in self.novedades] + [(timezone.localdate() - self.desde).days + 1])

    @property
    def urgente(self):
        return (self.reportado_dos_veces or self.dias >= 3
                or any(c.clase == C.SERVICIO for c in self.correos)
                or bool(self.ticket and self.ticket.prioridad in ("alta", "critica")))

    @property
    def paso(self):
        """Qué sigue: programar el ticket que ya existe, crear el ticket o, si no se sabe la sede, ubicarla."""
        if self.ticket:
            return f"ticket {self.ticket.radicado} listo para programar"
        if self.novedades and not self.sede:
            return "falta elegir la sede de la cuenta"
        if self.correos and not self.novedades:
            return "falta crear el ticket desde el correo"
        return "falta crear el ticket"

    @property
    def url(self):
        if self.ticket:
            return reverse("cronograma:semana") + f"?d={proximo_lunes().isoformat()}"
        if self.novedades and self.sede:
            return reverse("buzon:monitoreo_radicar") + "?novedades=" + ",".join(str(n.pk) for n in self.novedades)
        if self.correos:
            return self.correos[0].get_absolute_url()
        return reverse("buzon:monitoreo")

    @property
    def accion(self):
        if self.ticket:
            return "Programar"
        if self.novedades and not self.sede:
            return "Elegir sede"
        return "Crear ticket" if self.novedades else "Revisar"

    def renglon(self):
        """Una línea para el correo diario y las alertas, sin «Etiqueta: valor» (la plantilla lo volvería tabla)."""
        if self.correos or self.novedades:
            verbo = "Lo reportan" if " y " in self.fuentes else "Lo reporta"
            origen = f"{verbo} {self.fuentes}, desde el {self.desde:%d/%m}"
        else:  # solo el ticket: se dice cuándo se radicó
            origen = f"Radicado el {self.desde:%d/%m}"
        texto = f"{self.lugar} — {self.que}. {origen}; {self.paso}."
        return " ".join(texto.replace(": ", " — ").split())


def _menciona_sede(texto, sede):
    """Si el texto (ya normalizado) habla de la sede: su abonado o todas las palabras propias de su nombre."""
    if sede.abonado and normalizar(sede.abonado) and f" {normalizar(sede.abonado)} " in f" {texto} ":
        return True
    propias = [p for p in normalizar(sede.nombre).split() if p not in GENERICAS and len(p) >= 3]
    palabras = set(texto.split())
    return bool(propias) and all(p in palabras for p in propias)


def _empresas_del_correo(correo):
    return [correo.empresa] if correo.empresa_id else list(correo.empresas.all())


def _de_prueba(empresa):
    return bool(empresa) and empresa.razon_social.upper().startswith("PRUEBA")


def por_programar(hoy=None):
    """La lista sin repetir, primero lo urgente y luego lo más antiguo. Si las tablas del buzón aún no existen
    (sin la migración), solo trae los tickets."""
    from accounts.models import Sede
    from cronograma.models import Actividad
    from tickets.models import Ticket

    hoy = hoy or timezone.localdate()
    renglones = {}

    def renglon(clave, **datos):
        if clave not in renglones:
            renglones[clave] = PorProgramar(clave, **datos)
        return renglones[clave]

    # 1. Tickets técnicos por programar que no tienen visita del día de hoy en adelante
    con_visita = set(Actividad.objects.filter(Q(fecha__gte=hoy) | Q(fecha_hasta__gte=hoy), ticket__isnull=False)
                     .values_list("ticket_id", flat=True))
    tickets = (Ticket.objects.filter(area=Ticket.Area.TECNICA, estado__in=Ticket.ESTADOS_PROGRAMABLES)
               .exclude(pk__in=con_visita).exclude(empresa__razon_social__istartswith="PRUEBA")
               .select_related("empresa", "sede", "sede__empresa").order_by("creado"))
    por_ticket = {}
    for t in tickets:
        clave = f"s{t.sede_id}" if t.sede_id else f"t{t.pk}"
        r = renglon(clave, empresa=t.empresa, sede=t.sede)
        if r.ticket is None:
            r.ticket = t
        por_ticket[t.pk] = r

    try:
        novedades = list(NovedadMonitoreo.objects.filter(estado=NovedadMonitoreo.Estado.ABIERTA)
                         .select_related("sede", "sede__empresa", "empresa").order_by("primera_fecha"))
        correos = list(CorreoCliente.objects.filter(estado=CorreoCliente.Estado.NUEVO)
                       .filter(Q(clase__in=[C.SERVICIO, C.COTIZACION]) | Q(ticket_id__in=list(por_ticket)))
                       .select_related("empresa", "ticket").prefetch_related("empresas").order_by("primer_recibido"))
    except DatabaseError:
        novedades, correos = [], []

    # 2. Las fallas de la central: con sede, en el renglón de la sede; sin sede, por cuenta
    for n in novedades:
        empresa = n.empresa or (n.sede.empresa if n.sede_id else None)
        if _de_prueba(empresa):
            continue
        if n.sede_id:
            renglon(f"s{n.sede_id}", empresa=empresa, sede=n.sede).novedades.append(n)
        else:
            renglon(f"c{normalizar(n.cuenta)}", empresa=empresa, cuenta=n.cuenta).novedades.append(n)

    # 3. Los correos: con la sede que mencionan o con el ticket del que hablan; si no, en su propio renglón
    sedes_activas = {}
    for c in correos:
        empresas = [e for e in _empresas_del_correo(c) if not _de_prueba(e)]
        if not empresas and _empresas_del_correo(c):
            continue  # solo de clientes de prueba
        if c.ticket_id in por_ticket:
            por_ticket[c.ticket_id].correos.append(c)
            continue
        texto = normalizar(f"{c.asunto} {c.cuerpo}")
        ids = {e.pk for e in empresas}
        candidatos = [r for r in renglones.values() if r.sede and r.sede.empresa_id in ids
                      and _menciona_sede(texto, r.sede)]
        if not candidatos and len(empresas) == 1:
            empresa = empresas[0]
            if empresa.pk not in sedes_activas:
                sedes_activas[empresa.pk] = list(Sede.objects.filter(empresa=empresa, activa=True)[:2])
            unica = sedes_activas[empresa.pk]
            if len(unica) == 1:
                candidatos = [renglon(f"s{unica[0].pk}", empresa=empresa, sede=unica[0])]
            else:
                candidatos = [renglon(f"s{s.pk}", empresa=empresa, sede=s)
                              for s in Sede.objects.filter(empresa=empresa, activa=True)
                              if _menciona_sede(texto, s)][:1]
        if len(candidatos) == 1:
            candidatos[0].correos.append(c)
        else:
            renglon(f"m{c.pk}", empresa=empresas[0] if len(empresas) == 1 else None).correos.append(c)

    lista = [r for r in renglones.values() if r.ticket or r.correos or r.novedades]
    return sorted(lista, key=lambda r: (not r.urgente, r.desde, r.lugar))


def novedades_ya_avisadas(lista=None):
    """Las novedades de la central que ya salen junto a un correo del cliente o a un ticket por programar: «Mi día»
    y el menú no las vuelven a contar aparte."""
    try:
        lista = por_programar() if lista is None else lista
    except DatabaseError:
        return set()
    return {n.pk for r in lista if r.correos or r.ticket for n in r.novedades}
