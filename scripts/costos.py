"""Sprint 7: costos reales por operación con los tokens y tiempos MEDIDOS (reemplaza las estimaciones de la Eval 2).

Fuentes de los datos:
  - Lectura de bases: tokens guardados en cada Extraccion (desde el 13/12/2026) y su duración.
  - Preguntas: el último data/resultados/respuestas/respuestas_*.json (scripts/evaluar_respuestas.py).
Supuestos (se pueden cambiar abajo): precios por millón de tokens de los modelos en la nube, dólar, tarifa eléctrica y
consumo del PC en carga (no medido con instrumento).

Uso (desde radar-licitaciones):  python -m scripts.costos
"""
import json
from pathlib import Path

from sqlmodel import select

from app import db
from app.db import Extraccion

DOLAR = 999.10           # CLP por USD (mindicador.cl, 16/11/2026, el mismo de la Eval 2)
LUZ = 242                # CLP por kWh (tarifa BT1 2026, Eval 2)
WATTS_EN_CARGA = 300     # PC con la GPU trabajando (supuesto, no medido)
NUBE = {                 # USD por millón de tokens (entrada, salida)
    "Gemini 2.5 Flash-Lite": (0.10, 0.40),
    "Gemini 3.5 Flash-Lite": (0.30, 2.50),
}
MES_TIPO = {"bases": 500, "preguntas": 2000}  # el mismo mes tipo de la Eval 2


def costo_nube(entrada: float, salida: float, precios: tuple[float, float]) -> float:
    return (entrada * precios[0] + salida * precios[1]) / 1e6 * DOLAR


def costo_local(segundos: float) -> float:
    return segundos / 3600 * WATTS_EN_CARGA / 1000 * LUZ


def main() -> None:
    with db.sesion() as s:
        medidas = [e for e in s.exec(select(Extraccion).where(Extraccion.tokens_entrada.is_not(None))).all()]
    print("Lecturas de bases con tokens medidos:")
    for e in medidas:
        print(f"  {e.licitacion_codigo}: {e.paginas} págs. ({e.paginas_ocr or 0} con OCR) · "
              f"{e.tokens_entrada:,} entrada / {e.tokens_salida:,} salida · {e.segundos / 60:.1f} min")
    paginas = sum(e.paginas for e in medidas)
    por_pagina = (sum(e.tokens_entrada for e in medidas) / paginas, sum(e.tokens_salida for e in medidas) / paginas)
    seg_por_pagina = sum(e.segundos for e in medidas) / paginas
    print(f"  Promedio por página: {por_pagina[0]:.0f} entrada / {por_pagina[1]:.0f} salida · {seg_por_pagina:.0f} s\n")

    archivos = sorted(Path("data/resultados/respuestas").glob("respuestas_*.json"))
    respuestas = [r for r in json.loads(archivos[-1].read_text(encoding="utf-8"))["respuestas"] if r["tokens_entrada"]]
    pregunta = (sum(r["tokens_entrada"] for r in respuestas) / len(respuestas),
                sum(r["tokens_salida"] for r in respuestas) / len(respuestas))
    seg_pregunta = sum(r["segundos"] for r in respuestas) / len(respuestas)
    print(f"Preguntas ({len(respuestas)} medidas): {pregunta[0]:.0f} entrada / {pregunta[1]:.0f} salida · "
          f"{seg_pregunta:.0f} s (incluye Guardian en CPU)\n")

    paginas_tipo = 60  # bases típicas (la mediana de las reales está entre 50 y 65)
    bases = (por_pagina[0] * paginas_tipo, por_pagina[1] * paginas_tipo)
    print(f"| Operación | Local (luz) | " + " | ".join(NUBE) + " |")
    print("|---|---|" + "---|" * len(NUBE))
    print(f"| Leer bases de {paginas_tipo} págs. | ${costo_local(seg_por_pagina * paginas_tipo):,.1f} | "
          + " | ".join(f"${costo_nube(*bases, p):,.1f}" for p in NUBE.values()) + " |")
    print(f"| Una pregunta | ${costo_local(seg_pregunta):,.2f} | "
          + " | ".join(f"${costo_nube(*pregunta, p):,.2f}" for p in NUBE.values()) + " |")
    mes_local = MES_TIPO["bases"] * costo_local(seg_por_pagina * paginas_tipo) + MES_TIPO["preguntas"] * costo_local(seg_pregunta)
    print(f"| Mes tipo ({MES_TIPO['bases']} bases, {MES_TIPO['preguntas']} preguntas), solo uso | ${mes_local:,.0f} | "
          + " | ".join(f"${MES_TIPO['bases'] * costo_nube(*bases, p) + MES_TIPO['preguntas'] * costo_nube(*pregunta, p):,.0f}"
                       for p in NUBE.values()) + " |")
    horas = (MES_TIPO["bases"] * seg_por_pagina * paginas_tipo + MES_TIPO["preguntas"] * seg_pregunta) / 3600
    print(f"\nTiempo de GPU del mes tipo en local: {horas:.0f} h ({horas / 720:.0%} del mes): "
          f"{'cabe' if horas < 720 else 'NO cabe'} en un solo PC")


if __name__ == "__main__":
    main()
