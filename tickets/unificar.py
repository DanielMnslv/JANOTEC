"""Unificar clientes y sedes repetidos (10/12/2026).

Al importar desde varios Excel, un mismo cliente quedó registrado con nombres distintos (p. ej. tres «Bioagrícola»:
uno con 36 sedes, otro con 20 y otro con 1) y algunas sedes quedaron dos veces dentro del mismo cliente. Aquí se
juntan sin perder nada:

* **Clientes**: todo lo del cliente repetido (sedes, tickets, actas, usuarios, encargados, oportunidades, activos) pasa
  al cliente que queda; los datos vacíos del que queda se completan con los del repetido (NIT, ciudad, correo…) y el
  repetido se elimina.
* **Sedes**: dentro del cliente que queda, las sedes que son la misma se juntan en una. Son la misma si tienen el mismo
  **número de abonado** o el mismo nombre (sin tildes, mayúsculas, signos, la palabra «sede», lo que va entre
  paréntesis ni el nombre del cliente: «BIOAGRICOLA SEDE CORALINA» = «Bioagrícola Coralina»). Queda la que tiene
  más historial; sus tickets, actas, equipos, planes de mantenimiento y activos pasan a ella, y los datos vacíos
  se completan con los de las otras. Si dos sedes traen distinto número de abonado, queda el del registro más
  reciente (la última importación).

``plan_*`` arma la vista previa (no cambia nada); ``unificar_*`` aplica, en una sola transacción.
"""
import re
import unicodedata

from django.db import transaction

from accounts.models import Empresa, Sede

CAMPOS_EMPRESA = ["nit", "ciudad", "direccion", "telefono", "email_contacto", "codigo", "aprueban_ingreso"]
CAMPOS_SEDE = ["departamento", "ciudad", "direccion", "abonado", "contacto_nombre", "contacto_cargo",
               "contacto_telefono", "contacto_email"]
PALABRAS_VACIAS = {"SEDE", "DE", "DEL", "LA", "LAS", "EL", "LOS", "Y"}


def _sin_tildes(texto):
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().upper()


def clave_cliente(razon_social):
    """«BIOAGRÍCOLA DEL LLANO S.A. E.S.P.» y «Bioagricola del Llano SA ESP» dan la misma clave."""
    t = re.sub(r"[^A-Z0-9 ]", " ", _sin_tildes(razon_social))
    t = re.sub(r"\b(S ?A ?S|S ?A|E ?S ?P|BIC|LTDA|EMPRESA DE SERVICIOS PUBLICOS|BICDEL|EN REORGANIZACION)\b", " ", t)
    return " ".join(t.split()[:3])


def clave_sede(nombre, quitar=()):
    t = re.sub(r"\([^)]*\)", " ", _sin_tildes(nombre))
    palabras = [p for p in re.sub(r"[^A-Z0-9 ]", " ", t).split() if p not in PALABRAS_VACIAS and p not in quitar]
    return "".join(palabras)


def _palabras_cliente(*empresas):
    """La primera palabra del nombre del cliente («BIOAGRICOLA»), que suele repetirse en el nombre de la sede."""
    return {_sin_tildes(e.razon_social).split()[0] for e in empresas if e.razon_social.split()}


def posibles_repetidos(empresa):
    """Otros clientes con nombre muy parecido (para sugerirlos al unificar)."""
    clave = clave_cliente(empresa.razon_social)
    return [e for e in Empresa.objects.exclude(pk=empresa.pk).order_by("razon_social") if clave_cliente(e.razon_social) == clave]


def _peso(sede):
    """Cuánto historial tiene una sede: la que más tiene es la que queda."""
    from cronograma.models import EquipoInstalado

    return (sede.tickets.count() + sede.actas.count() + EquipoInstalado.objects.filter(sede=sede).count()
            + sede.planes_mantenimiento.count())


def grupos_de_sedes(sedes, quitar=()):
    """Las sedes que son la misma, unidas por abonado o por nombre (cada grupo: la que queda primero)."""
    sedes = list(sedes)
    padre = {s.pk: s.pk for s in sedes}

    def raiz(x):
        while padre[x] != x:
            padre[x] = padre[padre[x]]
            x = padre[x]
        return x

    por_clave = {}
    for s in sedes:
        claves = [("n", clave_sede(s.nombre, quitar))]
        if s.abonado.strip():
            claves.append(("a", s.abonado.strip().lstrip("0")))
        for c in claves:
            if c[1] and c in por_clave:
                padre[raiz(s.pk)] = raiz(por_clave[c])
            elif c[1]:
                por_clave[c] = s.pk
    grupos = {}
    for s in sedes:
        grupos.setdefault(raiz(s.pk), []).append(s)
    resultado = []
    for lista in grupos.values():
        if len(lista) > 1:
            lista.sort(key=lambda s: (-_peso(s), not s.activa, s.pk))
            resultado.append(lista)
    return sorted(resultado, key=lambda g: g[0].nombre.lower())


def _reasignar(origen, destino, saltar=()):
    """Todo lo que apunta a ``origen`` pasa a ``destino`` (por cada relación del modelo)."""
    for rel in origen._meta.related_objects:
        if rel.many_to_many or rel.get_accessor_name() in saltar:
            continue
        rel.related_model._base_manager.filter(**{rel.field.name: origen}).update(**{rel.field.name: destino})


def _completar(destino, origen, campos):
    cambio = []
    for c in campos:
        if not getattr(destino, c) and getattr(origen, c):
            setattr(destino, c, getattr(origen, c))
            cambio.append(c)
    return cambio


def _juntar_sede(queda, sobra):
    from cronograma.models import PlanMantenimiento

    # Planes de mantenimiento del mismo sistema: queda el de la sede que queda, con las ejecuciones de ambos
    for plan in PlanMantenimiento.objects.filter(sede=sobra):
        igual = PlanMantenimiento.objects.filter(sede=queda, sistema=plan.sistema).first()
        if igual is None:
            continue
        plan.ejecuciones.update(plan=igual)
        if plan.ultimo_realizado and (not igual.ultimo_realizado or plan.ultimo_realizado > igual.ultimo_realizado):
            igual.ultimo_realizado = plan.ultimo_realizado
        igual.activo = igual.activo or plan.activo
        igual.save()
        plan.delete()
    _reasignar(sobra, queda)
    _completar(queda, sobra, CAMPOS_SEDE)
    # Distinto número de abonado: vale el de la importación más reciente
    if sobra.abonado.strip() and sobra.abonado.strip() != queda.abonado.strip() and sobra.pk > queda.pk:
        queda.abonado = sobra.abonado.strip()
    queda.activa = queda.activa or sobra.activa
    sobra.delete()


def plan_clientes(destino, origenes):
    """Vista previa: qué se mueve y qué sedes se juntan (no cambia nada)."""
    origenes = [o for o in origenes if o.pk != destino.pk]
    quitar = _palabras_cliente(destino, *origenes)
    todas = list(Sede.objects.filter(empresa__in=[destino, *origenes]).select_related("empresa"))
    grupos = grupos_de_sedes(todas, quitar)
    juntadas = sum(len(g) - 1 for g in grupos)
    return {"destino": destino, "origenes": origenes, "grupos": grupos, "sedes_antes": len(todas),
            "sedes_despues": len(todas) - juntadas,
            "tickets": sum(o.tickets.count() for o in origenes), "actas": sum(o.actas.count() for o in origenes)}


@transaction.atomic
def unificar_clientes(destino, origenes, grupos=None):
    """Pasa todo lo de ``origenes`` a ``destino``, junta las sedes repetidas y elimina los clientes repetidos.
    ``grupos``: listas de ids de sedes a juntar (la primera queda); si no se dan, todas las que propone el plan."""
    plan = plan_clientes(destino, origenes)
    if grupos is None:
        grupos = [[s.pk for s in g] for g in plan["grupos"]]
    for origen in plan["origenes"]:
        cambio = _completar(destino, origen, CAMPOS_EMPRESA)
        for campo in ("nit", "codigo"):  # únicos: se liberan en el repetido antes de pasarlos
            if campo in cambio:
                setattr(origen, campo, None)
                origen.save(update_fields=[campo])
        destino.activa = destino.activa or origen.activa
        destino.save()
        # Las sedes que llegan se marcan un momento con «·id»: MySQL compara nombres sin mayúsculas ni tildes
        # («BIOAGRICOLA BODEGA…» = «Bioagrícola Bodega…») y chocarían con las del destino antes de juntarse
        for s in origen.sedes.all():
            s.nombre = f"{s.nombre[:140]} ·{s.pk}"
            s.save(update_fields=["nombre"])
        _reasignar(origen, destino)
        origen.delete()
    juntadas = unificar_sedes_repetidas(destino, grupos)
    for s in destino.sedes.filter(nombre__regex=r" ·[0-9]+$"):  # las que llegaron y no se juntaron
        base = re.sub(r" ·\d+$", "", s.nombre)
        for nombre in (base, f"{base} (2)", f"{base} (3)"):
            if not destino.sedes.filter(nombre=nombre).exclude(pk=s.pk).exists():
                s.nombre = nombre
                s.save(update_fields=["nombre"])
                break
    return {"clientes": len(plan["origenes"]), "sedes_juntadas": juntadas}


def plan_sedes(empresa):
    return grupos_de_sedes(empresa.sedes.all(), _palabras_cliente(empresa))


@transaction.atomic
def unificar_sedes_repetidas(empresa, grupos=None):
    """Junta cada grupo de sedes repetidas del cliente en la primera. Devuelve cuántas sedes se juntaron."""
    n = 0
    if grupos is None:
        grupos = [[s.pk for s in g] for g in plan_sedes(empresa)]
    for grupo in grupos:
        queda = Sede.objects.get(pk=grupo[0], empresa=empresa)
        for pk in grupo[1:]:
            _juntar_sede(queda, Sede.objects.get(pk=pk, empresa=empresa))
            n += 1
        base = re.sub(r" ·\d+$", "", queda.nombre)
        if not empresa.sedes.filter(nombre=base).exclude(pk=queda.pk).exists():
            queda.nombre = base
        queda.save()
    return n


@transaction.atomic
def unificar_dos_sedes(queda, sobra):
    """Junta a mano dos sedes del mismo cliente que la plataforma no reconoció como la misma."""
    if queda.pk == sobra.pk or queda.empresa_id != sobra.empresa_id:
        raise ValueError("Las dos sedes deben ser distintas y del mismo cliente.")
    _juntar_sede(queda, sobra)
    queda.save()
