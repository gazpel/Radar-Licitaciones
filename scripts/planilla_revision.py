"""Medición de exactitud (Sprint 7): planilla para revisar a mano lo que el radar extrajo de las bases.

Uso (desde radar-licitaciones):
    python -m scripts.planilla_revision exportar CODIGO [CODIGO ...] [--muestra N]   -> crea o actualiza la planilla
    python -m scripts.planilla_revision medir                          -> calcula la exactitud con lo marcado

La planilla (data/resultados/exactitud/revision_bases.xlsx) tiene:
- Hoja "Datos extraídos": una fila por dato (tipo, descripción, página, cita, nivel ✅🟡🟠🔴) con la columna
  "¿Correcto?" para marcar con el PDF abierto: Sí / Parcial / No.
- Hoja "Faltantes": datos importantes de las bases que el radar NO encontró (se anotan a mano).
Al exportar de nuevo, lo ya marcado se conserva (se busca por el id del dato).

Con --muestra N se revisan N datos al azar por base (semilla fija por código: la misma muestra cada vez),
más hasta 3 🔴 extra por base para saber si ocultarlos es correcto. La precisión general se calcula solo con
la muestra al azar (es representativa); los 🔴 extra solo entran en el desglose por nivel.

Qué se mide:
- Precisión: de los datos que el radar muestra, ¿cuántos son correctos? (por nivel de verificación y por tipo)
- Cobertura: de los datos importantes de cada base, ¿cuántos encontró? (correctos / (correctos + faltantes))
"""
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from app import db
from app.bases import hallazgos_vigentes, ultima_extraccion
from app.db import Licitacion
from app.verificacion import ICONO, Nivel

ARCHIVO = Path("data/resultados/exactitud/revision_bases.xlsx")
COLUMNAS = ["id", "Código", "Licitación", "Modelo", "Tipo", "Descripción del radar", "Pág.", "Texto del PDF (cita)",
            "Nivel", "¿Correcto?", "Comentario", "Muestra"]
ANCHOS = [7, 16, 28, 12, 16, 45, 6, 60, 13, 11, 35, 10]
EXTRA_ROJOS = 3
FALTANTES = ["Código", "Tipo", "Dato importante que el radar no encontró", "Pág."]
TIPOS = ["informacion_general", "plazo", "requisito", "documento", "garantia", "criterio_evaluacion", "multa"]


def _marcas_previas() -> tuple[dict, list]:
    if not ARCHIVO.exists():
        return {}, []
    libro = load_workbook(ARCHIVO)
    marcas = {fila[0]: (fila[9], fila[10]) for fila in libro["Datos extraídos"].iter_rows(min_row=2, values_only=True)
              if fila[0] is not None}
    faltantes = [fila for fila in libro["Faltantes"].iter_rows(min_row=2, values_only=True) if any(fila)]
    return marcas, faltantes


def _muestra(codigo: str, hallazgos: list, n: int | None) -> list[tuple]:
    """(hallazgo, motivo) a revisar: todos, o n al azar más hasta EXTRA_ROJOS 🔴 fuera de la muestra."""
    if not n or n >= len(hallazgos):
        return [(h, "todos") for h in hallazgos]
    azar = random.Random(codigo)
    elegidos = azar.sample(hallazgos, n)
    ids = {h.id for h in elegidos}
    rojos = [h for h in hallazgos if h.nivel == "sin_respaldo" and h.id not in ids]
    extra = azar.sample(rojos, min(EXTRA_ROJOS, len(rojos)))
    return [(h, "azar") for h in elegidos] + [(h, "extra 🔴") for h in extra]


def exportar(codigos: list[str], muestra: int | None = None) -> None:
    marcas, faltantes = _marcas_previas()
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Datos extraídos"
    hoja.append(COLUMNAS)
    validacion = DataValidation(type="list", formula1='"Sí,Parcial,No"', allow_blank=True)
    hoja.add_data_validation(validacion)
    total = 0
    totales = []
    with db.sesion() as s:
        for codigo in codigos:
            extraccion = ultima_extraccion(s, codigo)
            licitacion = s.get(Licitacion, codigo)
            if extraccion is None or extraccion.en_curso:
                print(f"  {codigo}: sin lectura terminada, se omite")
                continue
            todos = sorted(hallazgos_vigentes(s, codigo), key=lambda h: h.id)
            elegidos = sorted(_muestra(codigo, todos, muestra),
                              key=lambda par: (TIPOS.index(par[0].tipo) if par[0].tipo in TIPOS else 9, par[0].pagina))
            for h, motivo in elegidos:
                correcto, comentario = marcas.get(h.id, (None, None))
                hoja.append([h.id, codigo, licitacion.nombre[:60] if licitacion else "", extraccion.modelo, h.tipo,
                             h.descripcion, h.pagina, h.texto_real or h.cita, f"{ICONO[Nivel(h.nivel)]} {h.nivel}",
                             correcto, comentario, motivo])
            total += len(elegidos)
            totales.append([codigo, len(todos), extraccion.paginas, extraccion.paginas_ocr or 0, extraccion.modelo])
            print(f"  {codigo}: {len(elegidos)} de {len(todos)} datos ({extraccion.paginas} págs., {extraccion.modelo})")
    validacion.add(f"J2:J{max(2, total + 1)}")
    for i, ancho in enumerate(ANCHOS, start=1):
        hoja.column_dimensions[hoja.cell(1, i).column_letter].width = ancho
    for fila in hoja.iter_rows(min_row=2):
        for celda in fila:
            celda.alignment = Alignment(wrap_text=True, vertical="top")
        fila[9].fill = PatternFill("solid", fgColor="FFF2CC")
    for celda in hoja[1]:
        celda.font = Font(bold=True)
    hoja.freeze_panes = "F2"

    hoja_f = libro.create_sheet("Faltantes")
    hoja_f.append(FALTANTES)
    for fila in faltantes:
        hoja_f.append(list(fila))
    tipos = DataValidation(type="list", formula1='"' + ",".join(TIPOS) + '"', allow_blank=True)
    hoja_f.add_data_validation(tipos)
    tipos.add("B2:B500")
    for letra, ancho in zip("ABCD", [16, 20, 80, 6]):
        hoja_f.column_dimensions[letra].width = ancho
    for celda in hoja_f[1]:
        celda.font = Font(bold=True)

    hoja_b = libro.create_sheet("Bases")
    hoja_b.append(["Código", "Datos extraídos (total)", "Páginas", "Páginas con OCR", "Modelo"])
    for fila in totales:
        hoja_b.append(fila)

    ayuda = libro.create_sheet("Instrucciones", 0)
    for linea in [
        "Revisión a mano de la lectura de bases (Sprint 7)",
        "",
        "1. Abre el PDF de las bases (data/bases/<código>.pdf o desde el panel).",
        "2. En 'Datos extraídos', para cada fila marca la columna amarilla ¿Correcto?:",
        "   Sí = el dato es correcto y la página es la correcta.",
        "   Parcial = el dato es correcto pero incompleto, impreciso o con la página equivocada.",
        "   No = el dato es incorrecto (no dice eso, o lo malinterpretó).",
        "   Los 🔴 sin_respaldo no se muestran en el panel: márcalos igual, sirven para saber si ocultarlos fue correcto.",
        "3. En 'Faltantes' anota los datos IMPORTANTES que el radar no encontró (fecha de cierre, garantías,",
        "   documentos obligatorios, criterios de evaluación, multas, plazo de entrega, forma de pago).",
        "   No hace falta anotar todo: solo lo que una PyME necesitaría para decidir y postular.",
        "4. Guarda y avísale a Claude: 'python -m scripts.planilla_revision medir' calcula los resultados.",
    ]:
        ayuda.append([linea])
    ayuda["A1"].font = Font(bold=True, size=13)
    ayuda.column_dimensions["A"].width = 110

    ARCHIVO.parent.mkdir(parents=True, exist_ok=True)
    libro.save(ARCHIVO)
    print(f"\n{total} datos en {ARCHIVO} ({sum(1 for v in marcas.values() if v[0])} ya marcados se conservaron)")


def medir() -> None:
    libro = load_workbook(ARCHIVO)
    filas = [f for f in libro["Datos extraídos"].iter_rows(min_row=2, values_only=True) if f[0] is not None]
    faltantes = [f for f in libro["Faltantes"].iter_rows(min_row=2, values_only=True) if any(f)]
    marcadas = [f for f in filas if f[9] in ("Sí", "Parcial", "No")]
    representativas = [f for f in marcadas if (f[11] if len(f) > 11 else "todos") != "extra 🔴"]
    totales = {f[0]: f[1] for f in libro["Bases"].iter_rows(min_row=2, values_only=True) if f[0]} \
        if "Bases" in libro.sheetnames else {}
    print(f"{len(marcadas)}/{len(filas)} datos marcados · {len(faltantes)} faltantes anotados\n")
    puntos = {"Sí": 1.0, "Parcial": 0.5, "No": 0.0}

    def precision(grupo):
        conteo = Counter(f[9] for f in grupo)
        estricta = conteo["Sí"] / len(grupo) if grupo else 0
        return {"n": len(grupo), "si": conteo["Sí"], "parcial": conteo["Parcial"], "no": conteo["No"],
                "precision_estricta": round(estricta, 3),
                "precision_con_parciales": round(sum(puntos[f[9]] for f in grupo) / len(grupo), 3) if grupo else 0}

    resultado = {"total": precision(representativas), "por_nivel": {}, "por_tipo": {}, "por_base": {}, "cobertura": {}}
    mostrados = [f for f in representativas if "sin_respaldo" not in f[8]]
    resultado["mostrados_en_panel"] = precision(mostrados)
    for clave, indice in (("por_nivel", 8), ("por_tipo", 4), ("por_base", 1)):
        grupos = defaultdict(list)
        for f in (marcadas if clave == "por_nivel" else representativas):
            grupos[f[indice]].append(f)
        resultado[clave] = {k: precision(v) for k, v in sorted(grupos.items())}
    faltan_por_base = Counter(f[0] for f in faltantes)
    for codigo, datos in resultado["por_base"].items():
        # Con muestra: correctos estimados = precisión de la muestra × total de datos de la base
        encontrados = round(datos["precision_con_parciales"] * totales[codigo]) if codigo in totales \
            else datos["si"] + datos["parcial"]
        resultado["cobertura"][codigo] = {"encontrados": encontrados, "faltantes": faltan_por_base[codigo],
                                          "cobertura": round(encontrados / max(1, encontrados + faltan_por_base[codigo]), 3)}

    for titulo, clave in (("Por nivel de verificación", "por_nivel"), ("Por tipo", "por_tipo"), ("Por base", "por_base")):
        print(titulo)
        for k, v in resultado[clave].items():
            print(f"  {k:<26} n={v['n']:<4} Sí {v['si']:<4} Parcial {v['parcial']:<3} No {v['no']:<3} "
                  f"precisión {v['precision_estricta']:.0%} ({v['precision_con_parciales']:.0%} contando parciales)")
        print()
    m = resultado["mostrados_en_panel"]
    print(f"Lo que ve la PyME (sin los 🔴 ocultos): precisión {m['precision_estricta']:.0%} "
          f"({m['precision_con_parciales']:.0%} contando parciales), n={m['n']}")
    print("Cobertura por base:", {k: f"{v['cobertura']:.0%}" for k, v in resultado["cobertura"].items()})
    destino = ARCHIVO.with_name("resultado_exactitud.json")
    destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGuardado en {destino}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "exportar":
        argumentos = sys.argv[2:]
        n = None
        if "--muestra" in argumentos:
            i = argumentos.index("--muestra")
            n = int(argumentos[i + 1])
            del argumentos[i:i + 2]
        exportar(argumentos, muestra=n)
    elif sys.argv[1:] == ["medir"]:
        medir()
    else:
        print(__doc__)
