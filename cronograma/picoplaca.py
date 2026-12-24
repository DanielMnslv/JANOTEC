"""Pico y placa de los vehículos de JANOTEC (24/12/2026).

- ``revisar(...)``: dice si un vehículo tiene restricción el día y la hora en que se pide. El formulario del
  cronograma no deja guardar la actividad mientras haya un bloqueo, y sugiere el otro vehículo o una hora de salida.
- ``revisar_con_ia(...)``: cada semana (y cada día mientras falte la regla de la ciudad base) la IA busca en internet
  el decreto vigente de cada ciudad. Si cambió, deja la regla como propuesta y avisa al Coordinador TIC para que la
  revise contra el decreto y la apruebe. Nada de lo que propone la IA bloquea el cronograma sin esa aprobación.

Supuestos: los vehículos salen de la ciudad base (PICO_PLACA_CIUDAD_BASE, por defecto Villavicencio). Si la visita es
en otra ciudad se revisa la hora de salida en la ciudad base y el horario de la visita en la ciudad de destino.
"""
import json
import logging
import os
import re
import unicodedata
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .festivos import es_festivo, nombre_festivo
from .models import VEHICULOS, Actividad, PicoPlaca, RevisionPicoPlaca

log = logging.getLogger(__name__)

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def ciudad_base():
    return getattr(settings, "PICO_PLACA_CIUDAD_BASE", "") or os.environ.get("PICO_PLACA_CIUDAD_BASE", "") or "Villavicencio"


def normal(texto):
    """«Bogotá D.C.» → «bogota», «Yopal, Casanare» → «yopal»: sin tildes, minúsculas, sin departamento ni D.C."""
    t = re.split(r",| - |\(", texto or "")[0]
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower().strip()
    t = re.sub(r"\s*,?\s*d\.?\s*c\.?$", "", t)
    return re.sub(r"\s+", " ", t)


def _hora(t):
    """06:30 → «6:30 a. m.»"""
    sufijo = "a. m." if t.hour < 12 else "p. m."
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {sufijo}"


def reglas_de(ciudad, dia, aprobadas=True):
    """Reglas de la ciudad que rigen ese día."""
    n = normal(ciudad)
    if not n:
        return []
    return [r for r in PicoPlaca.objects.filter(aprobada=aprobadas, desde__lte=dia).filter(Q(hasta__isnull=True) | Q(hasta__gte=dia))
            if normal(r.ciudad) == n]


def restricciones(placa, ciudad, dia, inicio, fin):
    """[(regla, (franja_inicio, franja_fin))] en que la placa no puede circular entre ``inicio`` y ``fin`` (horas).

    Si ``inicio == fin`` se revisa ese solo momento (la hora de salida).
    """
    placa = (placa or "").strip().upper()
    if not placa or not placa[-1].isdigit():
        return []
    salida = []
    for regla in reglas_de(ciudad, dia):
        if regla.exenta(placa) or (es_festivo(dia) and not regla.aplica_festivos):
            continue
        if placa[-1] not in regla.digitos(dia):
            continue
        for a, b in regla.lista_franjas():
            cruza = (a <= inicio < b) if inicio == fin else (inicio < b and fin > a)
            if cruza:
                salida.append((regla, (a, b)))
    return salida


def ciudad_destino(ticket=None, sede=""):
    """Municipio de la sede de la visita: el de la sede del ticket o, si no, el de una sede con ese nombre."""
    if ticket is not None and getattr(ticket, "sede_id", None) and ticket.sede.ciudad:
        return ticket.sede.ciudad
    if sede:
        from accounts.models import Sede

        filtro = Sede.objects.filter(nombre__iexact=sede.strip()).exclude(ciudad="")
        if ticket is not None and getattr(ticket, "empresa_id", None):
            filtro = filtro.filter(empresa_id=ticket.empresa_id) or filtro
        s = filtro.first()
        if s:
            return s.ciudad
    return ""


def _texto(placa, ciudad, dia, regla, franja, motivo):
    digitos = " y ".join(sorted(regla.digitos(dia), key=lambda d: (d == "0", d)))
    norma = f" · {regla.decreto}" if regla.decreto else ""
    return (f"El {placa} tiene pico y placa en {ciudad} el {DIAS[dia.weekday()]} {dia:%d/%m/%Y} de {_hora(franja[0])} a "
            f"{_hora(franja[1])} (placas {digitos}{norma}) {motivo}.")


def revisar(placa, fecha, hasta, salida, hora_inicio, hora_fin, destino=""):
    """(bloqueos, avisos) del vehículo en los días ``fecha``…``hasta``.

    - En la ciudad base: toda la actividad (desde la salida hasta el fin) si la visita es en la misma ciudad; si es en
      otra, solo la hora de salida del primer día.
    - En la ciudad de destino (si tiene regla): el horario de la visita, cada día.
    - El regreso no tiene hora: si ese día hay restricción en la tarde, queda como aviso, no como bloqueo.
    """
    bloqueos, avisos = [], []
    if not (placa and fecha and hora_inicio and hora_fin):
        return bloqueos, avisos
    hasta = hasta if hasta and hasta >= fecha else fecha
    base = ciudad_base()
    en_base = not destino or normal(destino) == normal(base)
    if destino and not en_base and not any(reglas_de(destino, fecha + timedelta(days=i)) for i in range((hasta - fecha).days + 1)):
        rev = RevisionPicoPlaca.objects.filter(clave=normal(destino)).first()
        if rev is None:
            avisos.append(f"{destino} todavía no se ha revisado: la IA lo revisa en la próxima revisión (5:45 a. m.). "
                          "Si sabe que allá hay pico y placa, regístrelo en Cronograma → Pico y placa.")
    salida = salida or hora_inicio
    dia = fecha
    while dia <= hasta:
        if en_base:
            desde = min(salida, hora_inicio)
            for regla, franja in restricciones(placa, base, dia, desde, hora_fin):
                bloqueos.append(_texto(placa, base, dia, regla, franja,
                                       f"y la actividad va de {_hora(desde)} a {_hora(hora_fin)}"))
        else:
            if dia == fecha:
                for regla, franja in restricciones(placa, base, dia, salida, salida):
                    bloqueos.append(_texto(placa, base, dia, regla, franja, f"y la salida es a las {_hora(salida)}"))
            for regla, franja in restricciones(placa, destino, dia, hora_inicio, hora_fin):
                bloqueos.append(_texto(placa, destino, dia, regla, franja,
                                       f"y la visita va de {_hora(hora_inicio)} a {_hora(hora_fin)}"))
            if dia == hasta:
                for regla, franja in restricciones(placa, base, dia, max(hora_fin, time(12, 0)), time(23, 59)):
                    avisos.append(f"Al regresar ese día, el {placa} no puede entrar a {base} entre {_hora(franja[0])} "
                                  f"y {_hora(franja[1])}: planee el regreso antes o después.")
        dia += timedelta(days=1)
    return list(dict.fromkeys(bloqueos)), list(dict.fromkeys(avisos))


def vehiculo_ocupado(placa, fecha, hasta, hora_inicio, hora_fin, excluir=None):
    """La otra actividad que ya tiene pedido ese vehículo en esos días y horas."""
    hasta = hasta if hasta and hasta >= fecha else fecha
    otras = (Actividad.objects.filter(vehiculo=True, vehiculo_placa=placa, fecha__lte=hasta)
             .filter(Q(vehiculo_hasta__gte=fecha) | Q(vehiculo_hasta__isnull=True, fecha__gte=fecha)))
    if excluir:
        otras = otras.exclude(pk=excluir)
    for o in otras:
        ultimo = o.vehiculo_hasta or o.ultimo_dia
        if ultimo > o.fecha or hasta > fecha or (o.hora_inicio < hora_fin and o.hora_fin > hora_inicio):
            return o
    return None


def sugerencias(placa, fecha, hasta, salida, hora_inicio, hora_fin, destino="", excluir=None):
    """Qué hacer en vez: el otro vehículo si está libre y sin restricción, o la hora de salida que sí sirve."""
    salida_txt = []
    for otra, nombre in VEHICULOS:
        if otra == placa:
            continue
        b, _ = revisar(otra, fecha, hasta, salida, hora_inicio, hora_fin, destino)
        if not b:
            ocupada = vehiculo_ocupado(otra, fecha, hasta, hora_inicio, hora_fin, excluir)
            if ocupada:
                salida_txt.append(f"El {nombre} no tiene restricción, pero ya está pedido para {ocupada.cliente} "
                                  f"({ocupada.fecha:%d/%m}).")
            else:
                salida_txt.append(f"Use el {nombre}: no tiene pico y placa en esas fechas y está libre.")
    base = ciudad_base()
    if destino and normal(destino) != normal(base):
        for regla, (a, b) in restricciones(placa, base, fecha, salida or hora_inicio, salida or hora_inicio):
            antes = (datetime.combine(fecha, a) - timedelta(minutes=15)).time()
            salida_txt.append(f"O cambie la salida del {placa} a antes de las {_hora(antes)} o después de las {_hora(b)}.")
    return salida_txt


def para_actividad(act):
    """Bloqueos vigentes de una actividad ya guardada (para pintarla en rojo en el cronograma)."""
    if not act.vehiculo or not act.vehiculo_placa:
        return []
    destino = ciudad_destino(act.ticket if act.ticket_id else None, act.sede)
    bloqueos, _ = revisar(act.vehiculo_placa, act.fecha, act.vehiculo_hasta or act.ultimo_dia, act.vehiculo_hora_salida,
                          act.hora_inicio, act.hora_fin, destino)
    return bloqueos


def calendario(dias=14, desde=None):
    """[(día, festivo, [(placa, nombre, [textos de restricción en la ciudad base])])] para la página de pico y placa."""
    desde = desde or timezone.localdate()
    base = ciudad_base()
    filas = []
    for i in range(dias):
        dia = desde + timedelta(days=i)
        placas = []
        for placa, nombre in VEHICULOS:
            textos = [f"{_hora(a)} a {_hora(b)}" for _, (a, b) in restricciones(placa, base, dia, time(0, 0), time(23, 59))]
            placas.append((placa, nombre, textos))
        filas.append((dia, nombre_festivo(dia), placas))
    return filas


def actividades_en_conflicto(desde=None, dias=60):
    """Actividades ya programadas con vehículo que quedaron con pico y placa (p. ej. al aprobar un decreto nuevo)."""
    desde = desde or timezone.localdate()
    qs = (Actividad.objects.filter(vehiculo=True).exclude(vehiculo_placa="")
          .filter(Actividad.q_entre(desde, desde + timedelta(days=dias))).select_related("ticket__sede"))
    return [(a, b) for a in qs if (b := para_actividad(a))]


# --- Revisión con IA ------------------------------------------------------------------------------------------

VARIABLE_CLAVE = "PICOPLACA_API_KEY"


def clave():
    """Variable del .env con la clave: la propia del módulo o, si no está, la del asistente."""
    from config import ia

    for variable in (VARIABLE_CLAVE, "ASISTENTE_API_KEY"):
        if ia.disponible(variable):
            return variable
    return None


SISTEMA = (
    "Eres un asistente de movilidad para una empresa colombiana de seguridad electrónica que agenda visitas técnicas "
    "con sus vehículos particulares. Investigas con la búsqueda web la medida de pico y placa para VEHÍCULOS "
    "PARTICULARES (no taxis, no motos, no carga) de una ciudad de Colombia. Prefiere la fuente oficial (alcaldía o "
    "secretaría de movilidad) y luego medios reconocidos. No inventes: si no encuentras un decreto claro, dilo. "
    "Responde SOLO con un objeto JSON, sin texto antes ni después, con estas claves: "
    '{"hay_medida": bool, "decreto": str, "desde": "AAAA-MM-DD" o null, "hasta": "AAAA-MM-DD" o null, '
    '"lunes": "dígitos separados por coma o vacío", "martes": "...", "miercoles": "...", "jueves": "...", '
    '"viernes": "...", "sabado": "...", "domingo": "...", "franjas": "HH:MM-HH:MM, HH:MM-HH:MM", '
    '"aplica_festivos": bool, "fuente": "url", "notas": "zonas, excepciones o rotaciones, en español, breve", '
    '"confianza": "alta" | "media" | "baja"}. '
    "Si la rotación cambia por semestre o trimestre, entrega la que rige hoy o la próxima ya decretada, con sus fechas. "
    "OJO: algunas ciudades (como Bogotá) no rotan por día de la semana sino por FECHA PAR O IMPAR del mes: en ese caso "
    'agrega "modo": "par_impar", "pares": dígitos que NO circulan en fechas pares, "impares": dígitos que NO circulan '
    'en fechas impares, y deja vacíos lunes a domingo. Si rota por día de la semana usa "modo": "semana". Si hay fechas '
    'puntuales en que se levanta la medida (p. ej. 31 de diciembre), ponlas en "dias_sin_medida" como AAAA-MM-DD '
    "separadas por coma. Que una ciudad tenga una suspensión temporal no significa que no tenga medida: entrega la regla "
    "y las fechas de la suspensión en dias_sin_medida o en notas."
)


def _json_de(texto):
    m = re.search(r"\{.*\}", texto or "", re.S)
    if not m:
        raise ValueError("sin JSON")
    return json.loads(m.group(0))


def _fecha(valor):
    try:
        return date.fromisoformat(valor) if valor else None
    except ValueError:
        return None


def _digitos(valor):
    return ",".join(sorted({c for c in str(valor or "") if c.isdigit()}, key=lambda d: (d == "0", d)))


def _igual(regla, datos):
    campos = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
    return (regla.modo == datos.get("modo", "semana") and _digitos(regla.pares) == datos.get("pares", "")
            and _digitos(regla.impares) == datos.get("impares", "")
            and all(_digitos(getattr(regla, c)) == datos[c] for c in campos)
            and regla.desde == datos["desde"] and regla.hasta == datos["hasta"]
            and regla.franjas.replace(" ", "") == datos["franjas"].replace(" ", ""))


def consultar_ia(ciudad, hoy=None, departamento=""):
    """Pregunta a Claude (con búsqueda web) la regla de la ciudad. Devuelve el dict ya limpio o lanza ia.IANoDisponible."""
    from config import ia

    variable = clave()
    if not variable:
        raise ia.IANoDisponible("La IA no está activada: falta PICOPLACA_API_KEY (o ASISTENTE_API_KEY) en el .env.")
    hoy = hoy or timezone.localdate()
    r = ia.pedir(variable, sistema=SISTEMA, modelo=os.environ.get("PICOPLACA_MODELO", "claude-sonnet-5-5"),
                 mensajes=[{"role": "user", "content": f"Hoy es {hoy:%Y-%m-%d}. Municipio: {ciudad}{', ' + departamento if departamento else ''}, Colombia. Muchos municipios pequeños no tienen pico y placa: en ese caso responde hay_medida false. ¿Cuál es el "
                                                        "pico y placa para vehículos particulares que rige hoy y el "
                                                        "próximo ya decretado?"}],
                 max_tokens=4000, herramientas=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}],
                 quien="Pico y placa", timeout=300.0)
    try:
        crudo = _json_de(r.texto)
    except ValueError:
        raise ia.IANoDisponible("La IA no devolvió la regla en el formato esperado.")
    datos = {c: _digitos(crudo.get(c)) for c in ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]}
    modo = "par_impar" if str(crudo.get("modo") or "") == "par_impar" else "semana"
    datos.update(modo=modo, pares=_digitos(crudo.get("pares")), impares=_digitos(crudo.get("impares")),
                 dias_sin_medida=",".join(f.strip() for f in str(crudo.get("dias_sin_medida") or "").split(",")
                                          if _fecha(f.strip()))[:300])
    datos.update(hay_medida=bool(crudo.get("hay_medida")), decreto=str(crudo.get("decreto") or "")[:150],
                 desde=_fecha(crudo.get("desde")), hasta=_fecha(crudo.get("hasta")),
                 franjas=str(crudo.get("franjas") or "")[:100], aplica_festivos=bool(crudo.get("aplica_festivos")),
                 fuente=str(crudo.get("fuente") or "")[:500], notas=str(crudo.get("notas") or ""),
                 confianza=str(crudo.get("confianza") or "baja"), tokens=r.tokens_entrada + r.tokens_salida)
    return datos


def revisar_con_ia(ciudades, hoy=None):
    """Consulta cada ciudad y crea una propuesta (sin aprobar) si la IA encuentra una regla distinta a las guardadas.

    Devuelve [(ciudad, resultado, propuesta o None)] con un texto corto por ciudad para el registro.
    """
    from config import ia

    hoy = hoy or timezone.localdate()
    resultados = []
    for item in ciudades:
        ciudad, depto = (item, "") if isinstance(item, str) else item
        try:
            d = consultar_ia(ciudad, hoy, depto)
        except ia.IANoDisponible as e:
            resultados.append((ciudad, f"no se pudo consultar: {e}", None))
            continue
        RevisionPicoPlaca.objects.update_or_create(clave=normal(ciudad), defaults=dict(
            ciudad=ciudad, departamento=depto, revisada=timezone.now(), hay_medida=d["hay_medida"],
            resultado=(f"{d['decreto'] or 'con medida'}" if d["hay_medida"] else "sin pico y placa")
                      + f" (confianza {d['confianza']})"))
        if not d["hay_medida"] or not d["desde"] or not (any(d[c] for c in PicoPlaca.DIAS) or d["pares"] or d["impares"]):
            resultados.append((ciudad, f"la IA no encuentra pico y placa decretado (confianza {d['confianza']})", None))
            continue
        if d["hasta"] and d["hasta"] < hoy:
            resultados.append((ciudad, "la IA solo encontró una medida ya vencida", None))
            continue
        existentes = [r for r in PicoPlaca.objects.all() if normal(r.ciudad) == normal(ciudad)]
        if any(_igual(r, d) for r in existentes):
            resultados.append((ciudad, "sin cambios: la regla ya está registrada", None))
            continue
        if not d["franjas"]:
            d["franjas"] = "06:30-09:30, 17:00-20:00"
            d["notas"] = ("La IA no encontró el horario exacto: revíselo. " + d["notas"]).strip()
        propuesta = PicoPlaca.objects.create(
            ciudad=ciudad, decreto=d["decreto"], desde=d["desde"], hasta=d["hasta"],
            **{c: d[c] for c in PicoPlaca.DIAS}, modo=d["modo"], pares=d["pares"], impares=d["impares"],
            dias_sin_medida=d["dias_sin_medida"], franjas=d["franjas"], aplica_festivos=d["aplica_festivos"],
            fuente=d["fuente"], notas=f"[Confianza de la IA: {d['confianza']}] {d['notas']}".strip(),
            aprobada=False, propuesta_ia=True)
        resultados.append((ciudad, "NUEVA REGLA PROPUESTA: revisar y aprobar", propuesta))
    nuevas = [p for _, _, p in resultados if p]
    if nuevas:
        avisar_propuestas(nuevas)
    return resultados


def avisar_propuestas(propuestas):
    """Correo al Coordinador TIC y a quien lleva el cronograma: hay reglas nuevas por aprobar."""
    from django.urls import reverse

    from accounts.models import Usuario
    from tickets import notificaciones as notif

    correos = {u.email for u in list(Usuario.coordinadores()) + list(Usuario.encargados_cronograma()) if u.email}
    if not correos:
        return
    lineas = ["Hola,", "", "La revisión automática de pico y placa encontró reglas nuevas o cambiadas. No bloquean el "
              "cronograma hasta que alguien las compare con el decreto y las apruebe:", ""]
    for p in propuestas:
        lineas.append(f"- {p.ciudad}: {p.decreto or 'sin número de decreto'} · del {p.desde:%d/%m/%Y}"
                      + (f" al {p.hasta:%d/%m/%Y}" if p.hasta else "") + " · "
                      + ", ".join(f"{d} {g}" for d, g in p.tabla()) + f" · {p.franjas}")
    lineas += ["", f"Revisar y aprobar: {settings.SITIO_URL.rstrip('/')}{reverse('cronograma:pico_placa')}", "",
               "— Plataforma JANOTEC"]
    notif._enviar("Pico y placa: hay reglas nuevas por aprobar", "\n".join(lineas), sorted(correos))


def _sedes_por_ciudad():
    """{clave: (municipio, departamento)} de las sedes activas de clientes activos."""
    from accounts.models import Sede

    salida = {}
    for ciudad, depto in (Sede.objects.filter(activa=True, empresa__activa=True).exclude(ciudad="")
                          .values_list("ciudad", "departamento").distinct()):
        salida.setdefault(normal(ciudad), (re.split(r",| - |\(", ciudad)[0].strip(), depto or ""))
    return salida


def ciudades_a_revisar(hoy=None, maximo=None, todas=False):
    """[(municipio, departamento)] que toca revisar hoy, en orden de prioridad.

    Entran la ciudad base, PICO_PLACA_CIUDADES, las ciudades con reglas, los destinos de las visitas con vehículo de las
    próximas 3 semanas y TODOS los municipios con sedes activas (Meta y demás departamentos). Cada una se revisa:
      - nunca revisada: ya (primero los destinos de visitas próximas);
      - con pico y placa: cada 7 días, o a diario si su regla venció y no hay otra para los próximos 14 días;
      - sin pico y placa: cada 30 días, o cada 7 si tiene una visita con vehículo en las próximas 3 semanas.
    ``maximo`` (PICO_PLACA_MAX_DIARIO, por defecto 8) limita las consultas por día; ``todas`` ignora los plazos.
    """
    hoy = hoy or timezone.localdate()
    if maximo is None:
        try:
            maximo = max(1, int(os.environ.get("PICO_PLACA_MAX_DIARIO", "") or 8))
        except ValueError:
            maximo = 8
    sedes = _sedes_por_ciudad()
    candidatas = {}  # clave → [municipio, departamento, prioridad, visita_proxima]

    def agregar(nombre, prioridad, proxima=False):
        clave = normal(nombre)
        if not clave:
            return
        municipio, depto = sedes.get(clave, (re.split(r",| - |\(", nombre)[0].strip(), ""))
        actual = candidatas.get(clave)
        if actual is None:
            candidatas[clave] = [municipio, depto, prioridad, proxima]
        else:
            actual[2], actual[3] = min(actual[2], prioridad), actual[3] or proxima

    for a in (Actividad.objects.filter(vehiculo=True).filter(Actividad.q_entre(hoy, hoy + timedelta(days=21)))
              .select_related("ticket__sede")):
        destino = ciudad_destino(a.ticket if a.ticket_id else None, a.sede)
        if destino:
            agregar(destino, 0, proxima=True)
    agregar(ciudad_base(), 1)
    for c in os.environ.get("PICO_PLACA_CIUDADES", "").split(","):
        agregar(c, 2)
    for c in PicoPlaca.objects.filter(aprobada=True).values_list("ciudad", flat=True).distinct():
        agregar(c, 2)
    for clave, (municipio, _) in sedes.items():
        agregar(municipio, 3)

    revisiones = {r.clave: r for r in RevisionPicoPlaca.objects.filter(clave__in=list(candidatas))}
    ahora = timezone.now()
    pendientes = []
    for clave, (municipio, depto, prioridad, proxima) in candidatas.items():
        rev = revisiones.get(clave)
        if not todas and rev is not None:
            dias = (ahora - rev.revisada).total_seconds() / 86400
            tiene_regla = any(normal(r.ciudad) == clave for r in PicoPlaca.objects.filter(aprobada=True))
            if tiene_regla or rev.hay_medida:
                falta = not any(reglas_de(municipio, hoy + timedelta(days=i)) for i in range(14))
                plazo = 0.8 if falta else 6.8
            else:
                plazo = 6.8 if proxima else 29.8
            if dias < plazo:
                continue
        pendientes.append((prioridad, rev.revisada if rev else None, municipio, depto))
    pendientes.sort(key=lambda p: (p[0], p[1] is not None, p[1] or ahora))
    return [(m, d) for _, _, m, d in pendientes[:maximo]]


def falta_regla_base(hoy=None, dias=14):
    """True si en los próximos días hábiles la ciudad base no tiene ninguna regla aprobada (p. ej. a fin de año)."""
    hoy = hoy or timezone.localdate()
    return not any(reglas_de(ciudad_base(), hoy + timedelta(days=i)) for i in range(dias))
