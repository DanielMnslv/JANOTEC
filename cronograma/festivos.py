"""Festivos de Colombia (Ley 51 de 1983, «Ley Emiliani»), sin librerías externas.

Se usan para el pico y placa: los decretos de Villavicencio, Bogotá y casi todas las ciudades no lo aplican en festivos.
"""
from datetime import date, timedelta
from functools import lru_cache


def _pascua(anio):
    """Domingo de Pascua (algoritmo anónimo gregoriano)."""
    a, b, c = anio % 19, anio // 100, anio % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(anio, mes, dia)


def _al_lunes(d):
    """Los festivos «Emiliani» se corren al lunes siguiente (si ya es lunes, se queda)."""
    return d + timedelta(days=(7 - d.weekday()) % 7)


@lru_cache(maxsize=32)
def festivos(anio):
    """{fecha: nombre} con los 18 festivos del año."""
    p = _pascua(anio)
    fijos = {date(anio, 1, 1): "Año Nuevo", date(anio, 5, 1): "Día del Trabajo",
             date(anio, 7, 20): "Independencia", date(anio, 8, 7): "Batalla de Boyacá",
             date(anio, 12, 8): "Inmaculada Concepción", date(anio, 12, 25): "Navidad"}
    trasladables = {date(anio, 1, 6): "Reyes Magos", date(anio, 3, 19): "San José",
                    date(anio, 6, 29): "San Pedro y San Pablo", date(anio, 8, 15): "Asunción de la Virgen",
                    date(anio, 10, 12): "Día de la Raza", date(anio, 11, 1): "Todos los Santos",
                    date(anio, 11, 11): "Independencia de Cartagena"}
    resultado = dict(fijos)
    resultado.update({_al_lunes(d): n for d, n in trasladables.items()})
    resultado.update({p - timedelta(days=3): "Jueves Santo", p - timedelta(days=2): "Viernes Santo",
                      p + timedelta(days=43): "Ascensión del Señor", p + timedelta(days=64): "Corpus Christi",
                      p + timedelta(days=71): "Sagrado Corazón"})
    return resultado


def es_festivo(dia):
    return dia in festivos(dia.year)


def nombre_festivo(dia):
    return festivos(dia.year).get(dia, "")
