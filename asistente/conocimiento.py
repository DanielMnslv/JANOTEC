"""La base de conocimiento del asistente: la guía (guia/guia.md) y lo que el coordinador guardó en «Lo aprendido».

Para cada pregunta se buscan las secciones más parecidas por palabras (sin IA, gratis). Con IA, esas secciones son
lo único que el modelo puede usar para responder; sin IA, se muestran tal cual.
"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from tickets import aprendizaje
from tickets.aprendizaje import parecido


def palabras(texto):
    """Las raíces de las palabras con contenido (sus primeras cinco letras), para que «cotizaciones» encuentre
    «cotización» y «rechaza» encuentre «rechazó»."""
    return {p[:5] for p in aprendizaje.palabras(texto)}

GUIA = Path(__file__).resolve().parent / "guia" / "guia.md"


@dataclass
class Seccion:
    titulo: str
    texto: str
    origen: str = "guía"  # «guía» o «lo aprendido»

    @property
    def palabras(self):
        return palabras(f"{self.titulo} {self.texto}")

    @property
    def palabras_titulo(self):
        return palabras(self.titulo)


def puntaje(clave, seccion):
    """Cuánto responde la sección a la pregunta: las palabras de la pregunta que aparecen en el título pesan el doble
    que las del texto, y se suma el parecido general para desempatar."""
    if not clave:
        return 0.0
    texto, titulo = seccion.palabras, seccion.palabras_titulo
    if not clave & texto:
        return 0.0
    return len(clave & texto) / len(clave) + 2 * len(clave & titulo) / len(clave) + parecido(clave, texto)


@lru_cache(maxsize=1)
def secciones_guia():
    """Las secciones «## » de la guía, en orden."""
    secciones, titulo, lineas = [], None, []
    for linea in GUIA.read_text(encoding="utf-8").splitlines():
        if linea.startswith("## "):
            if titulo:
                secciones.append(Seccion(titulo, "\n".join(lineas).strip()))
            titulo, lineas = linea[3:].strip(), []
        elif titulo:
            lineas.append(linea)
    if titulo:
        secciones.append(Seccion(titulo, "\n".join(lineas).strip()))
    return tuple(secciones)


def secciones_aprendidas():
    from .models import NotaAprendida
    return [Seccion(n.titulo, n.texto, "lo aprendido") for n in NotaAprendida.objects.filter(activa=True)]


def buscar(pregunta, cuantas=4):
    """Las secciones más parecidas a la pregunta (guía y lo aprendido), de la más a la menos parecida."""
    clave = palabras(pregunta)
    puntuadas = [(puntaje(clave, s), s) for s in (*secciones_guia(), *secciones_aprendidas())]
    puntuadas = [(p, s) for p, s in puntuadas if p > 0]
    puntuadas.sort(key=lambda par: par[0], reverse=True)
    return [s for _p, s in puntuadas[:cuantas]]


def como_contexto(secciones):
    """Las secciones en el formato que recibe el modelo."""
    return "\n\n".join(f"<seccion origen=\"{s.origen}\" titulo=\"{s.titulo}\">\n{s.texto}\n</seccion>" for s in secciones)
