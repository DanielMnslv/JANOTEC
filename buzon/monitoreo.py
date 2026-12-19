"""Reporte diario de la central de monitoreo (18/12/2026).

La central de Seguridad Jano manda cada día una tabla de Excel con las alarmas y cámaras que tienen alguna falla:
abonado, app de la alarma, número de cámaras, cuenta y observación. Este módulo:

* lee esa tabla (``leer_excel``), venga por correo al buzón o subida por el coordinador;
* busca la sede de cada fila: por el abonado de alarma de la sede, por una cuenta que el coordinador ya asignó o,
  si no, por el nombre (esa queda marcada para revisar);
* guarda cada falla como una novedad de la sede (``importar``). Si la misma falla sigue en los reportes de los días
  siguientes, se actualiza la misma novedad; si un reporte posterior ya no la trae, queda marcada «no aparece»;
* cruza las novedades con lo que ya hay en la plataforma (``cruce``): correos del cliente por revisar, tickets
  abiertos de la sede y visitas ya programadas, para que la semana del cronograma quede completa.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from math import ceil

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import CorreoCliente, CuentaMonitoreo, NovedadMonitoreo, ReporteMonitoreo

E = NovedadMonitoreo.Estado
EXTENSIONES = (".xlsx", ".xlsm")
MAX_FILAS = 500
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
# Observaciones que no son una falla (por si la central manda la tabla completa y no solo lo filtrado)
SIN_FALLA = {"", "ok", "bien", "normal", "sin novedad", "sin novedades", "en linea", "funcionando", "operativo",
             "operativa", "conectado", "na", "n a", "no aplica"}
# Palabras que no ayudan a reconocer la sede en el nombre de la cuenta
VACIAS = {"cctv", "cct", "camaras", "camara", "alarma", "alarmas", "sede", "de", "del", "la", "el", "los", "las",
          "y", "en", "s", "a", "sa", "sas", "ltda", "v"}


def normalizar(texto):
    """Minúsculas, sin tildes ni signos, números sin ceros a la izquierda: «01 Cámara» y «1 camara» son lo mismo."""
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    texto = re.sub(r"\b0+(\d)", r"\1", texto)
    return " ".join(texto.split())


def _celda(valor):
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return " ".join(str(valor).split())


@dataclass
class Fila:
    abonado: str
    app: str
    camaras: str
    cuenta: str
    observacion: str


def _fecha_de_texto(texto):
    t = normalizar(texto)
    m = re.search(r"(\d{1,2}) (?:de )?([a-z]+) (?:de |del )?(\d{4})", t)
    if m and m.group(2) in MESES:
        try:
            return date(int(m.group(3)), MESES[m.group(2)], int(m.group(1)))
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", str(texto))
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    return None


def _fecha_en(filas):
    """La fecha del encabezado («FECHA: 17 DICIEMBRE 2026» o una celda con fecha)."""
    for fila in filas:
        for i, valor in enumerate(fila):
            if isinstance(valor, datetime):
                return valor.date()
            if isinstance(valor, date):
                return valor
            if valor and "fecha" in normalizar(valor):
                encontrada = _fecha_de_texto(valor)
                if not encontrada:
                    for siguiente in fila[i + 1:]:
                        if isinstance(siguiente, (datetime, date)):
                            return siguiente.date() if isinstance(siguiente, datetime) else siguiente
                        encontrada = encontrada or (_fecha_de_texto(siguiente) if siguiente else None)
                if encontrada:
                    return encontrada
    return None


def _columnas(encabezado):
    textos = [normalizar(v) for v in encabezado]
    if not (any("cuenta" in t for t in textos) and any("observ" in t for t in textos)):
        return None
    columnas = {}
    for j, t in enumerate(textos):
        if "abonad" in t:
            columnas.setdefault("abonado", j)
        elif "cuenta" in t:
            columnas.setdefault("cuenta", j)
        elif "observ" in t:
            columnas.setdefault("observacion", j)
        elif "camara" in t:
            columnas.setdefault("camaras", j)
        elif t.startswith("app") or "alarma" in t:
            columnas.setdefault("app", j)
    return columnas


def leer_excel(contenido):
    """(fecha o None, [Fila]) de la tabla de la central. ValueError si el archivo no es esa tabla."""
    import openpyxl

    try:
        libro = openpyxl.load_workbook(BytesIO(contenido), data_only=True)
    except Exception as e:  # noqa: BLE001 — cualquier archivo dañado o que no es Excel
        raise ValueError("No se pudo abrir el archivo: súbalo como Excel (.xlsx).") from e
    for hoja in libro.worksheets:
        filas = [list(f) for f in hoja.iter_rows(values_only=True)]
        for i, encabezado in enumerate(filas[:40]):
            columnas = _columnas(encabezado)
            if not columnas:
                continue
            leidas = []
            for fila in filas[i + 1:i + 1 + MAX_FILAS]:
                def valor(clave):
                    j = columnas.get(clave)
                    return _celda(fila[j]) if j is not None and j < len(fila) else ""
                cuenta, observacion = valor("cuenta"), valor("observacion")
                if not cuenta or normalizar(observacion) in SIN_FALLA:
                    continue
                leidas.append(Fila(valor("abonado")[:20], valor("app")[:40], valor("camaras")[:20], cuenta[:200],
                                   observacion))
            return _fecha_en(filas[:i + 1]), leidas
    raise ValueError("El archivo no tiene la tabla de la central (columnas «Cuentas» y «Observaciones»).")


class Emparejador:
    """Busca la sede de cada cuenta del reporte. Carga las sedes una sola vez por reporte."""

    def __init__(self):
        from accounts.models import Sede
        self._sedes = None
        self._Sede = Sede

    def sedes(self):
        if self._sedes is None:
            self._sedes = []
            for s in (self._Sede.objects.filter(activa=True, empresa__activa=True, empresa__es_del_grupo=False)
                      .select_related("empresa")):
                palabras = set(normalizar(f"{s.nombre} {s.empresa.razon_social}").split()) - VACIAS
                self._sedes.append((s, palabras))
        return self._sedes

    def emparejar(self, abonado, cuenta):
        M = NovedadMonitoreo.Emparejado
        numero = re.sub(r"\D", "", abonado or "")
        if numero:
            sedes = list(self._Sede.objects.filter(activa=True, abonado__in={abonado, numero, numero.lstrip("0")})
                         .select_related("empresa")[:2])
            if len(sedes) == 1:
                return sedes[0], M.ABONADO
        guardada = CuentaMonitoreo.objects.filter(clave=normalizar(cuenta)[:200]).select_related("sede__empresa").first()
        if guardada:
            return guardada.sede, M.CUENTA
        palabras = set(normalizar(cuenta).split()) - VACIAS
        palabras = {p for p in palabras if len(p) > 2 or p.isdigit()}
        if palabras:
            puntajes = sorted(((len(palabras & de_sede), s) for s, de_sede in self.sedes()), key=lambda x: -x[0])
            if puntajes and puntajes[0][0] >= max(1, ceil(len(palabras) * 0.6)) and (
                    len(puntajes) == 1 or puntajes[1][0] < puntajes[0][0]):
                return puntajes[0][1], M.NOMBRE
        return None, M.NINGUNO


def clave_de(sede, cuenta, observacion):
    lugar = f"s{sede.pk}" if sede else f"c{normalizar(cuenta)}"
    return f"{lugar}|{normalizar(observacion)}"[:300]


def importar(contenido, nombre_archivo, origen, usuario=None, remitente="", fecha_defecto=None):
    """Guarda el reporte y sus novedades. Devuelve el ReporteMonitoreo (con ``detalle`` por fila)."""
    fecha, filas = leer_excel(contenido)
    fecha = fecha or fecha_defecto or timezone.localdate()
    emparejador = Emparejador()
    with transaction.atomic():
        reporte = ReporteMonitoreo.objects.create(fecha=fecha, origen=origen, archivo=(nombre_archivo or "")[:200],
                                                  remitente=remitente or "", subido_por=usuario)
        vistas, detalle = set(), []
        nuevas = repetidas = sin_sede = 0
        for f in filas:
            sede, como = emparejador.emparejar(f.abonado, f.cuenta)
            clave = clave_de(sede, f.cuenta, f.observacion)
            if clave in vistas:
                continue
            vistas.add(clave)
            datos = {"abonado": f.abonado, "app": f.app, "camaras": f.camaras, "cuenta": f.cuenta,
                     "observacion": f.observacion}
            novedad = (NovedadMonitoreo.objects.select_for_update().filter(NovedadMonitoreo.q_pendientes(), clave=clave)
                       .order_by("-ultima_fecha").first())
            if novedad:
                repetidas += 1
                resultado = "mismo_dia" if novedad.ultima_fecha >= fecha else "sigue"
                if fecha > novedad.ultima_fecha:
                    novedad.veces += 1
                    novedad.ultima_fecha = fecha
                    for campo, valor in datos.items():
                        setattr(novedad, campo, valor)
                novedad.primera_fecha = min(novedad.primera_fecha, fecha)
                if novedad.ausente_desde and fecha >= novedad.ausente_desde:
                    novedad.ausente_desde = None
                novedad.reporte = reporte
                novedad.save()
            else:
                nuevas += 1
                resultado = "nueva"
                novedad = NovedadMonitoreo.objects.create(
                    clave=clave, reporte=reporte, sede=sede, empresa=sede.empresa if sede else None, emparejado=como,
                    primera_fecha=fecha, ultima_fecha=fecha, **datos)
            if not novedad.sede_id:
                sin_sede += 1
            detalle.append({"novedad": novedad.pk, "resultado": resultado})
        # Lo que seguía pendiente y este reporte ya no trae: quizá se resolvió (el coordinador lo confirma)
        (NovedadMonitoreo.objects.filter(NovedadMonitoreo.q_pendientes(), ultima_fecha__lt=fecha,
                                         ausente_desde__isnull=True)
         .exclude(clave__in=vistas).update(ausente_desde=fecha))
        reporte.filas, reporte.nuevas, reporte.repetidas, reporte.sin_sede = len(filas), nuevas, repetidas, sin_sede
        reporte.detalle = detalle
        reporte.save()
    return reporte


def pendientes():
    return (NovedadMonitoreo.objects.filter(NovedadMonitoreo.q_pendientes())
            .select_related("sede__empresa", "empresa", "ticket", "reporte"))


def por_programar():
    """Cuántas sedes tienen novedades sin ticket (para el menú y «Mi día»). Si la tabla aún no existe, 0.

    No cuenta las que ya salen junto a un correo del cliente o a un ticket por programar (buzon/programar.py): esas
    ya se avisan allí y no se repiten."""
    from django.db import DatabaseError

    from .programar import novedades_ya_avisadas
    try:
        avisadas = novedades_ya_avisadas()
        claves = set()
        for pk, sede_id, cuenta in (NovedadMonitoreo.objects.filter(estado=E.ABIERTA)
                                    .values_list("pk", "sede_id", "cuenta")):
            if pk not in avisadas:
                claves.add(sede_id or normalizar(cuenta))
        return len(claves)
    except DatabaseError:
        return 0


@dataclass
class Grupo:
    """Las novedades de una misma sede (o de una cuenta sin sede) con lo que ya hay de ese cliente en la plataforma."""
    clave: str
    sede: object
    empresa: object
    cuenta: str
    novedades: list
    correos: list
    tickets: list
    actividades: list

    @property
    def lugar(self):
        if self.sede:
            return f"{self.sede.empresa} · {self.sede.nombre}"
        return self.cuenta

    @property
    def sin_ticket(self):
        return [n for n in self.novedades if n.estado == E.ABIERTA]

    @property
    def ids_sin_ticket(self):
        return ",".join(str(n.pk) for n in self.sin_ticket)

    @property
    def desde(self):
        return min(n.primera_fecha for n in self.novedades)

    @property
    def ausentes(self):
        return [n for n in self.novedades if n.ausente_desde]


def cruce(novedades):
    """Agrupa por sede y busca, para cada una: correos de clientes por revisar, tickets abiertos y visitas próximas."""
    from cronograma.models import Actividad
    from tickets.models import Ticket

    novedades = list(novedades)
    grupos = {}
    for n in novedades:
        clave = f"s{n.sede_id}" if n.sede_id else f"c{normalizar(n.cuenta)}"
        if clave not in grupos:
            grupos[clave] = Grupo(clave, n.sede, n.empresa or (n.sede.empresa if n.sede_id else None), n.cuenta,
                                  [], [], [], [])
        grupos[clave].novedades.append(n)
    empresas = {g.empresa.pk for g in grupos.values() if g.empresa}
    if empresas:
        correos = list(CorreoCliente.objects.filter(estado=CorreoCliente.Estado.NUEVO)
                       .filter(Q(empresa_id__in=empresas) | Q(empresas__in=empresas)).distinct()
                       .prefetch_related("empresas"))
        tickets = list(Ticket.objects.filter(empresa_id__in=empresas, estado__in=Ticket.ESTADOS_ABIERTOS)
                       .select_related("sede").order_by("-creado"))
        hoy = timezone.localdate()
        actividades = list(Actividad.objects.filter(Q(fecha__gte=hoy) | Q(fecha_hasta__gte=hoy))
                           .filter(Q(ticket__empresa_id__in=empresas) | Q(ticket__isnull=True))
                           .select_related("ticket").order_by("fecha", "hora_inicio"))
        for g in grupos.values():
            if not g.empresa:
                continue
            g.correos = [c for c in correos if c.empresa_id == g.empresa.pk
                         or (not c.empresa_id and any(e.pk == g.empresa.pk for e in c.empresas.all()))]
            g.tickets = [t for t in tickets if t.empresa_id == g.empresa.pk and (not g.sede or t.sede_id in (None, g.sede.pk))]
            nombre_sede = normalizar(g.sede.nombre) if g.sede else ""
            g.actividades = [a for a in actividades
                             if (a.ticket_id and a.ticket.empresa_id == g.empresa.pk
                                 and (not g.sede or a.ticket.sede_id in (None, g.sede.pk)))
                             or (not a.ticket_id and nombre_sede and normalizar(a.sede) == nombre_sede)]
    orden = sorted(grupos.values(), key=lambda g: (g.sede is None, not g.sin_ticket, g.desde, g.lugar))
    return orden


def para_cronograma(programables):
    """Lo que el cronograma muestra al armar la semana: sedes con novedades sin ticket, y en cada ticket por
    programar cuántas novedades de monitoreo tiene su sede (para resolverlas en la misma visita)."""
    from django.db import DatabaseError
    try:
        abiertas = list(pendientes().filter(estado=E.ABIERTA))
    except DatabaseError:
        return []
    por_sede = {}
    for n in abiertas:
        if n.sede_id:
            por_sede.setdefault(n.sede_id, []).append(n)
    for t in programables:
        t.novedades_monitoreo_sede = por_sede.get(t.sede_id, []) if t.sede_id else []
    return cruce(abiertas)


def novedades_para_radicar(usuario, valor):
    """Las novedades sin ticket desde las que se radica (solo para quien ve los correos)."""
    from .permisos import ve_correos
    if not valor or not ve_correos(usuario):
        return []
    ids = [int(x) for x in str(valor).split(",") if x.strip().isdigit()][:50]
    return list(NovedadMonitoreo.objects.filter(pk__in=ids, estado=E.ABIERTA).select_related("sede__empresa", "empresa"))


def iniciales_de(novedades):
    """Datos del formulario de radicación sacados de las novedades de una sede."""
    primera = novedades[0]
    sede = primera.sede
    lineas = [f"- {n.observacion} ({n.cuenta}{', ' + n.camaras + ' cámaras' if n.camaras else ''}"
              f"{', app ' + n.app if n.app else ''}; reportada desde el {n.primera_fecha:%d/%m/%Y}"
              f"{', ' + str(n.veces) + ' días' if n.veces > 1 else ''})" for n in novedades]
    iniciales = {
        "falla_nombre": ("Novedad de la central de monitoreo: " + primera.observacion)[:120],
        "descripcion": "Reporte de la central de monitoreo de Seguridad Jano:\n" + "\n".join(lineas),
    }
    if sede:
        iniciales.update(empresa_nombre=sede.empresa.razon_social, sede_nombre=sede.nombre,
                         departamento=sede.departamento, municipio=sede.ciudad, direccion=sede.direccion)
        if sede.contacto_nombre:
            iniciales["contacto_nombre"] = sede.contacto_nombre
        if sede.contacto_telefono:
            iniciales["contacto_telefono"] = sede.contacto_telefono
        if sede.contacto_email:
            iniciales["contacto_email"] = sede.contacto_email.split(";")[0].strip()
    return iniciales


def ticket_creado(novedades, ticket, usuario):
    from tickets.models import Seguimiento
    for n in novedades:
        n.gestionar(E.TICKET, usuario, f"Radicado como {ticket.radicado}.", ticket=ticket)
    Seguimiento.objects.create(
        ticket=ticket, autor=usuario, tipo=Seguimiento.Tipo.NOTA_INTERNA, interno=True,
        mensaje="Radicado desde el reporte de la central de monitoreo: "
                + "; ".join(f"{n.cuenta}: {n.observacion}" for n in novedades)[:900])


def asignar_sede(novedad, sede, usuario):
    """El coordinador dice a qué sede corresponde la cuenta: se guarda para los reportes siguientes y se corrige en
    todas las novedades pendientes de esa misma cuenta."""
    clave_cuenta = normalizar(novedad.cuenta)[:200]
    CuentaMonitoreo.objects.update_or_create(clave=clave_cuenta, defaults={
        "nombre": novedad.cuenta[:200], "sede": sede, "creado_por": usuario})
    cambiadas = 0
    for n in NovedadMonitoreo.objects.filter(NovedadMonitoreo.q_pendientes()):
        if normalizar(n.cuenta)[:200] != clave_cuenta:
            continue
        n.sede, n.empresa = sede, sede.empresa
        n.emparejado = NovedadMonitoreo.Emparejado.CUENTA
        n.clave = clave_de(sede, n.cuenta, n.observacion)
        n.save(update_fields=["sede", "empresa", "emparejado", "clave"])
        cambiadas += 1
    return cambiadas


def adjuntos_de_reporte(mensaje):
    """[(nombre, bytes)] de los Excel adjuntos a un correo."""
    archivos = []
    try:
        for parte in mensaje.iter_attachments():
            nombre = parte.get_filename() or ""
            if nombre.lower().endswith(EXTENSIONES):
                contenido = parte.get_content()
                if isinstance(contenido, bytes):
                    archivos.append((nombre, contenido))
    except Exception:  # noqa: BLE001
        pass
    return archivos
