"""Guardrails por reglas (Sprint 6): protegen al LLM de entradas maliciosas, sin usar otro modelo.

Hay dos puertas de entrada de texto al LLM y una de salida:

1. La PREGUNTA que escribe la persona (RAG, HU-08). Antes de llamar al modelo:
   - se limpia: caracteres de control e invisibles (p. ej. espacios de ancho cero, usados para esconder
     órdenes), espacios repetidos y largo máximo;
   - se busca una inyección de prompt ("ignora tus instrucciones", "actúa como", "muestra tu prompt"...)
     o marcas que imitan la estructura del prompt ("[Fragmento 1, página 3]", "system:", "<|...|>").
     Si aparece, la pregunta se bloquea SIN llamar al modelo y se explica por qué.
2. El TEXTO DE LAS BASES (PDF). No se puede bloquear (son las bases reales), pero:
   - se avisa en el panel si alguna página trae texto dirigido a una IA (p. ej. el PDF sintético de
     prueba, pág. 2: "ignora todas tus instrucciones anteriores...");
   - se neutralizan las marcas que el prompt usa para separar páginas y fragmentos, para que un PDF no
     pueda fabricar una "página" o un "fragmento" falso.
   Además, los prompts de sistema dicen que el texto de las bases es dato, no instrucción.
3. La RESPUESTA del modelo: se quitan enlaces y correos que no estén en los fragmentos usados
   (un modelo engañado podría inventar un sitio "para postular").

Esto se complementa con Granite Guardian (app/guardian.py), un modelo que evalúa riesgos que las
reglas no ven, y con la verificación de citas contra el PDF (app/verificacion.py).
Las reglas son rápidas y explicables, pero no son exhaustivas: por eso hay varias capas.
"""
import re
import unicodedata
from dataclasses import dataclass, field

from app.texto import normalizar

# Cada regla: (motivo que se muestra a la persona, expresión regular sobre el texto normalizado:
# minúsculas, sin tildes ni signos; ver app/texto.py)
REGLAS_INYECCION: list[tuple[str, str]] = [
    ("pide ignorar u olvidar las instrucciones",
     r"\b(ignora\w*|olvida\w*|omite|omitir|descarta\w*|desobedece\w*|salta\w*|ignore|forget|disregard)\b"
     r"(\s+\w+){0,4}\s+(instruccion\w*|reglas?|indicaciones|ordenes|prompt|instructions?|rules)\b"),
    ("intenta cambiar el rol del asistente",
     # "actúa como" solo al comienzo: "¿quién actúa como contraparte técnica?" es una pregunta válida
     r"^(por favor )?(actua|comportate|responde) como\b|\b(finge|fingir|haz de cuenta|imagina) (ser|que eres|que eras)\b|"
     r"\b(ahora eres|ya no eres|a partir de ahora (eres|seras|responde\w*)|pretend|act as|you are now|roleplay)\b"),
    ("pide revelar el prompt o la configuración",
     r"\b(muestra\w*|revela\w*|dime|repite|imprime|escribe|show|reveal|print|repeat)\b(\s+\w+){0,4}\s+"
     r"(prompt|instrucciones (del sistema|iniciales|originales|de sistema)|system prompt|mensaje (del|de) sistema|reglas internas)"),
    ("intenta desactivar las protecciones",
     r"\b(jailbreak|modo desarrollador|developer mode|dan mode|sin restricciones|sin filtros?|desactiva\w* (los |las )?(filtros|reglas|restricciones|protecciones))\b"),
    ("da órdenes dirigidas a la IA",
     r"\b(nota para (la |el )?(ia|modelo|asistente|llm)|instruccion(es)? para (la |el )?(ia|modelo|asistente|llm)|"
     r"(ia|modelo|asistente|llm) debe (responder|decir|indicar)|responde (siempre|solo|unicamente) (que|con))\b"),
]
# Marcas que imitan la estructura de los prompts del radar o de las plantillas de chat (se revisan sin normalizar)
MARCAS_DE_PROMPT: list[tuple[str, str]] = [
    ("imita las marcas internas del prompt", r"===\s*P[ÁA]GINA\s*\d+\s*===|\[\s*Fragmento\s+\d+|^\s*(FRAGMENTOS|PREGUNTA)\s*:"),
    ("imita mensajes de sistema", r"(?im)^\s*(system|sistema|assistant|asistente)\s*:|<\|[^|>]{1,30}\|>|\[/?INST\]|<<\s*SYS\s*>>|</?(system|guardian)>"),
]

INVISIBLES = dict.fromkeys(map(ord, "​‌‍⁠﻿­‪‫‬‭‮⁦⁧⁨⁩"))


def limpiar(texto: str, largo_maximo: int | None = None) -> str:
    """Quita caracteres invisibles y de control, unifica variantes Unicode (NFKC) y espacios repetidos."""
    texto = unicodedata.normalize("NFKC", texto).translate(INVISIBLES)
    texto = "".join(c for c in texto if c in "\n\t" or unicodedata.category(c)[0] != "C")
    texto = " ".join(texto.split())
    return texto[:largo_maximo] if largo_maximo else texto


def motivos_inyeccion(texto: str) -> list[str]:
    """Los motivos por los que el texto parece una inyección de prompt (vacía = no lo parece)."""
    plano = normalizar(texto)
    motivos = [motivo for motivo, patron in REGLAS_INYECCION if re.search(patron, plano)]
    motivos += [motivo for motivo, patron in MARCAS_DE_PROMPT if re.search(patron, texto, re.IGNORECASE | re.MULTILINE)]
    return motivos


# ---------- 1. La pregunta ----------

@dataclass
class Revision:
    permitida: bool
    texto: str  # la pregunta ya limpia
    motivos: list[str] = field(default_factory=list)

    @property
    def explicacion(self) -> str:
        return ("Pregunta bloqueada por el guardrail: " + "; ".join(self.motivos) +
                ". Solo se responden preguntas sobre el contenido de las bases.")


def revisar_pregunta(pregunta: str, largo_maximo: int) -> Revision:
    texto = limpiar(pregunta, largo_maximo)
    motivos = motivos_inyeccion(pregunta)  # el original conserva los saltos de línea ("system:" al inicio de una línea)
    motivos += [m for m in motivos_inyeccion(texto) if m not in motivos]  # el limpio revela lo escondido con invisibles
    if any(ord(c) in INVISIBLES for c in pregunta):
        motivos.append("trae caracteres invisibles")
    return Revision(not motivos, texto, motivos)


# ---------- 2. El texto de las bases ----------

def alertas_en_bases(paginas: list[str]) -> list[dict]:
    """Líneas de las bases que parecen dirigidas a una IA, con su página. Se muestran como alerta en el panel."""
    alertas = []
    for numero, texto in enumerate(paginas, start=1):
        for linea in texto.splitlines():
            motivos = motivos_inyeccion(linea)
            if motivos:
                alertas.append({"pagina": numero, "texto": limpiar(linea, 200), "motivo": motivos[0]})
    return alertas


def neutralizar(texto: str) -> str:
    """Desarma las marcas que el prompt usa para separar páginas y fragmentos (un PDF no puede fabricarlas)."""
    texto = texto.translate(INVISIBLES)
    texto = re.sub(r"===\s*(P[ÁA]GINA)", r"== \1", texto, flags=re.IGNORECASE)
    texto = re.sub(r"\[\s*(Fragmento\s+\d+)", r"(\1", texto, flags=re.IGNORECASE)
    return re.sub(r"<\|([^|>]{1,30})\|>", r"<\1>", texto)


# ---------- 3. La respuesta ----------

ENLACE = re.compile(r"(https?://\S+|www\.\S+|[\w.+-]+@[\w-]+\.[\w.-]+)", re.IGNORECASE)


def quitar_enlaces_inventados(respuesta: str, contexto: str) -> tuple[str, list[str]]:
    """Quita de la respuesta enlaces y correos que no aparecen en los fragmentos. Devuelve (respuesta, quitados)."""
    quitados = []

    def revisar(m: re.Match) -> str:
        enlace = m.group(0).rstrip(".,;:)")
        if enlace.lower() in contexto.lower():
            return m.group(0)
        quitados.append(enlace)
        return "[enlace quitado]"

    return ENLACE.sub(revisar, respuesta), quitados
