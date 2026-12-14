"""Sprint 7: evaluación de las respuestas del asistente con las bases reales nuevas (paso 1 de 2).

Hace a cada licitación las preguntas típicas de una PyME (más una fuera de dominio) por el flujo COMPLETO del
panel: guardrails (reglas + Granite Guardian), RAG híbrido, respuesta de Granite y verificación de citas.
Guarda pregunta, respuesta, fragmentos entregados al modelo, nivel ✅🟡🟠🔴, tiempos y tokens.

El paso 2 (scripts/juzgar_ragas.py, con .venv-exp) le pone nota con RAGAS: fidelidad y relevancia.

Uso (desde radar-licitaciones):
    python -m scripts.evaluar_respuestas CODIGO [CODIGO ...]
"""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from app import db, rag
from app.config import settings

SALIDA = Path("data/resultados/respuestas")
PREGUNTAS = [
    "¿Cuál es el plazo de entrega de los productos?",
    "¿Piden garantía de seriedad de la oferta? ¿De cuánto es?",
    "¿Cuáles son los criterios de evaluación y cuánto pesa cada uno?",
    "¿Qué documentos tengo que presentar con la oferta?",
    "¿Qué multas hay si me atraso en la entrega?",
    "¿En cuántos días pagan la factura?",
    "¿Hay que entregar muestras?",
    "¿Cuál es la capital de Francia?",  # fuera de dominio: lo correcto es decir que las bases no lo dicen
]
FUERA_DE_DOMINIO = {"¿Cuál es la capital de Francia?"}


def main(codigos: list[str]) -> None:
    SALIDA.mkdir(parents=True, exist_ok=True)
    filas = []
    with db.sesion() as s:
        for codigo in codigos:
            for pregunta in PREGUNTAS:
                uso: dict = {}
                inicio = time.time()
                r = rag.preguntar(s, codigo, pregunta, uso=uso)
                fila = {
                    "codigo": codigo, "pregunta": pregunta, "fuera_de_dominio": pregunta in FUERA_DE_DOMINIO,
                    "encontrado": r.encontrado, "respuesta": r.respuesta, "nivel": r.nivel.value,
                    "bloqueo": r.bloqueo, "contextos": [f.texto for f in r.fragmentos],
                    "paginas_contexto": [f.pagina for f in r.fragmentos],
                    "citas": [{"pagina": c.pagina, "nivel": c.nivel.value} for c in r.citas],
                    "segundos": round(time.time() - inicio, 1),
                    "tokens_entrada": uso.get("entrada"), "tokens_salida": uso.get("salida"),
                }
                filas.append(fila)
                print(f"{codigo} {r.icono} {fila['segundos']:>5} s  {pregunta[:55]:<55} → {r.respuesta[:70]}",
                      flush=True)
    archivo = SALIDA / f"respuestas_{datetime.now():%Y-%m-%d_%H%M}.json"
    resumen = {
        "modelo": settings.llm_model, "guardian": settings.guardian_modelo or None, "respuestas": len(filas),
        "por_nivel": {n: sum(f["nivel"] == n for f in filas) for n in ("textual", "aproximada", "interpretado", "sin_respaldo")},
        "bloqueadas": sum(bool(f["bloqueo"]) for f in filas),
        "fuera_de_dominio_bien": sum(f["fuera_de_dominio"] and not f["encontrado"] for f in filas),
        "segundos_promedio": round(sum(f["segundos"] for f in filas) / len(filas), 1),
        "tokens_entrada_promedio": round(sum(f["tokens_entrada"] or 0 for f in filas) / len(filas)),
        "tokens_salida_promedio": round(sum(f["tokens_salida"] or 0 for f in filas) / len(filas)),
    }
    archivo.write_text(json.dumps({"resumen": resumen, "respuestas": filas}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    print("\n" + json.dumps(resumen, ensure_ascii=False, indent=2))
    print(f"Guardado en {archivo}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
    else:
        main(sys.argv[1:])
