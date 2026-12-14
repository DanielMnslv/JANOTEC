"""Afinidad sin IA (gratis): ordena los procesos traídos antes de gastar saldo en revisiones con Claude.

Suma puntos por lo que se puede comparar con los datos abiertos: el código UNSPSC principal contra los códigos del RUP,
las palabras de búsqueda en el objeto, el departamento y el valor. Cada punto y cada alerta queda con su motivo en
palabras, para que se vea por qué un proceso sale arriba o abajo. No reemplaza la revisión de requisitos.
"""
import unicodedata

from django.utils import timezone


def _normal(texto):
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return texto.upper()


def _digitos(codigo):
    """Los dígitos del código, sin el prefijo «V1.» con que el SECOP II publica los códigos UNSPSC."""
    texto = str(codigo or "").strip()
    if texto.upper().startswith("V1."):
        texto = texto[3:]
    return "".join(ch for ch in texto if ch.isdigit())


def afinidad_unspsc(codigo_proceso, codigos_rup):
    """(puntos, motivo) del código principal del proceso frente a los códigos inscritos en el RUP."""
    codigo = _digitos(codigo_proceso)
    if not codigo:
        return 0, "El proceso no publica código UNSPSC principal."
    rup = [_digitos(c) for c in codigos_rup if _digitos(c)]
    if not rup:
        return 0, "El perfil aún no tiene los códigos UNSPSC del RUP."
    if any(len(c) == 8 and c == codigo for c in rup):
        return 40, f"El código {codigo} está inscrito en el RUP."
    if any(c[:6] == codigo[:6] for c in rup):
        return 30, f"La clase {codigo[:6]} del código {codigo} está en el RUP."
    if any(c[:4] == codigo[:4] for c in rup):
        return 15, f"La familia {codigo[:4]} está en el RUP, pero no la clase {codigo[:6]}: revise si lo exige."
    return 0, f"El código {codigo} no está en el RUP: si el pliego lo exige, no se podría participar."


def calcular(proceso, perfil):
    """(afinidad 0-100, [motivos]) del proceso frente al perfil."""
    motivos = []
    if proceso.cerrado:
        return 0, ["La recepción de ofertas ya cerró."]
    puntos, motivo = afinidad_unspsc(proceso.codigo_unspsc, perfil.codigos.values_list("codigo", flat=True))
    motivos.append(motivo)
    objeto = _normal(f"{proceso.nombre} {proceso.descripcion}")
    encontradas = [p for p in perfil.lista("palabras_clave") if _normal(p) and _normal(p) in objeto]
    if encontradas:
        puntos += min(30, 15 + 5 * (len(encontradas) - 1))
        motivos.append("El objeto menciona: " + ", ".join(encontradas) + ".")
    departamentos = [_normal(d) for d in perfil.lista("departamentos")]
    if departamentos and any(d in _normal(proceso.departamento) for d in departamentos):
        puntos += 10
        motivos.append(f"Es en {proceso.departamento}, donde operamos.")
    valor = proceso.precio_base
    if valor:
        if perfil.valor_maximo and valor > perfil.valor_maximo:
            puntos -= 20
            motivos.append("El valor supera el máximo de interés del perfil.")
        elif perfil.valor_minimo and valor < perfil.valor_minimo:
            puntos -= 10
            motivos.append("El valor está por debajo del mínimo de interés del perfil.")
        else:
            puntos += 10
    if perfil.rup_vigente_hasta and perfil.rup_vigente_hasta < timezone.localdate():
        motivos.append("El RUP del perfil está vencido: casi todos los procesos lo exigen vigente y en firme.")
    if proceso.fecha_cierre:
        dias = (timezone.localtime(proceso.fecha_cierre).date() - timezone.localdate()).days
        if dias <= 2:
            motivos.append(f"Cierra en {dias} día{'s' if dias != 1 else ''}: poco tiempo para preparar la oferta.")
    return max(0, min(100, puntos)), motivos


def calificar(proceso, perfil):
    """Guarda la afinidad y sus motivos en el proceso."""
    proceso.afinidad, proceso.motivos_afinidad = calcular(proceso, perfil)
    proceso.save(update_fields=["afinidad", "motivos_afinidad"])
    return proceso.afinidad


def recalcular_todos(perfil):
    from .models import Proceso

    for proceso in Proceso.objects.exclude(seguimiento=Proceso.Seguimiento.DESCARTADO):
        calificar(proceso, perfil)
