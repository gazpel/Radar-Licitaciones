"""Sprint 7: le pone nota con RAGAS a las respuestas guardadas por scripts/evaluar_respuestas.py (paso 2 de 2).

Métricas (0 a 1):
  - Faithfulness (fidelidad): ¿lo que afirma la respuesta se deduce de los fragmentos que recibió el modelo?
  - Answer relevancy (relevancia): ¿la respuesta contesta lo que se preguntó?
Juez: Qwen3 8B (otra familia que Granite, para no autoevaluarse), sin razonamiento. Embeddings: granite-embedding.
Es lento (~50 s por respuesta), por eso se usa fuera de línea y no en el panel.

No importa nada de app/: corre con el entorno de experimentos, que tiene ragas instalado:
    .venv-exp/Scripts/python.exe -m scripts.juzgar_ragas data/resultados/respuestas/respuestas_<fecha>.json
"""
import asyncio
import json
import sys
import time
from pathlib import Path

from openai import AsyncOpenAI
from ragas.embeddings.base import embedding_factory
from ragas.llms import llm_factory
from ragas.metrics.collections import AnswerRelevancy, Faithfulness

JUEZ = "qwen3:8b"


async def main(entrada: Path) -> None:
    datos = json.loads(entrada.read_text(encoding="utf-8"))
    cliente = AsyncOpenAI(api_key="ollama", base_url="http://127.0.0.1:11434/v1")
    llm = llm_factory(JUEZ, provider="openai", client=cliente, reasoning_effort="none")
    emb = embedding_factory("openai", model="granite-embedding:278m", client=cliente)
    fidelidad, relevancia = Faithfulness(llm=llm), AnswerRelevancy(llm=llm, embeddings=emb)

    juzgadas = [r for r in datos["respuestas"] if r["encontrado"] and not r["bloqueo"]]
    for n, r in enumerate(juzgadas, start=1):
        inicio = time.time()
        for nombre, metrica, kwargs in (
                ("faithfulness", fidelidad, {"retrieved_contexts": r["contextos"]}),
                ("answer_relevancy", relevancia, {})):
            try:
                r[nombre] = (await metrica.ascore(user_input=r["pregunta"], response=r["respuesta"], **kwargs)).value
            except Exception as e:  # el juez a veces no cumple el formato
                r[nombre] = None
                print(f"   {nombre} falló: {type(e).__name__}", flush=True)
        r["segundos_juez"] = round(time.time() - inicio, 1)
        f, a = r["faithfulness"], r["answer_relevancy"]
        print(f"{n:2}/{len(juzgadas)} [{r['nivel']:<12}] fid {'-' if f is None else round(f, 2):<5} "
              f"rel {'-' if a is None else round(a, 2):<5} {r['segundos_juez']:>5} s  {r['codigo']} {r['pregunta'][:50]}",
              flush=True)

    def promedio(clave, filas):
        valores = [x[clave] for x in filas if x.get(clave) is not None]
        return round(sum(valores) / len(valores), 3) if valores else None

    datos["ragas"] = {
        "juez": JUEZ, "juzgadas": len(juzgadas),
        "faithfulness_promedio": promedio("faithfulness", juzgadas),
        "answer_relevancy_promedio": promedio("answer_relevancy", juzgadas),
        "faithfulness_por_nivel_radar": {n: promedio("faithfulness", [x for x in juzgadas if x["nivel"] == n])
                                         for n in ("textual", "aproximada", "interpretado", "sin_respaldo")},
        # Lo que la verificación por citas no ve: el radar dice ✅/🟡 pero RAGAS encuentra afirmaciones sin respaldo
        "verificada_pero_ragas_baja": [(x["codigo"], x["pregunta"], x["respuesta"], x["faithfulness"]) for x in juzgadas
                                       if x["nivel"] in ("textual", "aproximada") and (x.get("faithfulness") or 1) < 0.5],
        "segundos_juez_promedio": promedio("segundos_juez", juzgadas),
        "fallas_del_juez": sum(x.get("faithfulness") is None for x in juzgadas),
    }
    entrada.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + json.dumps(datos["ragas"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
