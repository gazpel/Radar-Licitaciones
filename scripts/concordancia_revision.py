"""Concordancia entre dos revisiones a mano de la misma muestra (Sprint 7).

Compara la columna "¿Correcto?" (Sí / Parcial / No) de dos planillas hechas con
`python -m scripts.planilla_revision exportar --muestra 25`, fila por fila según el id del dato.

    python -m scripts.concordancia_revision
    python -m scripts.concordancia_revision --a otra.xlsx --b otra2.xlsx

Entrega:
- acuerdo simple: % de filas con la misma marca;
- kappa de Cohen: acuerdo corregido por azar (> 0,8 casi perfecto; 0,6–0,8 sustancial; 0,4–0,6 moderado);
- la precisión según cada revisor y la lista de desacuerdos para resolverlos.
"""
import argparse
from collections import Counter
from pathlib import Path

import openpyxl

CARPETA = Path("data/resultados/exactitud")
MARCAS = ["Sí", "Parcial", "No"]


def leer(ruta: Path) -> dict[int, dict]:
    hoja = openpyxl.load_workbook(ruta, read_only=True, data_only=True)["Datos extraídos"]
    filas = list(hoja.iter_rows(values_only=True))
    cabecera = list(filas[0])
    datos = {}
    for fila in filas[1:]:
        registro = dict(zip(cabecera, fila))
        if registro.get("id") is None:
            continue
        marca = (registro.get("¿Correcto?") or "").strip()
        marca = {"Si": "Sí", "si": "Sí", "sí": "Sí", "parcial": "Parcial", "no": "No"}.get(marca, marca)
        registro["¿Correcto?"] = marca
        datos[int(registro["id"])] = registro
    return datos


def kappa(pares: list[tuple[str, str]]) -> float:
    n = len(pares)
    observado = sum(a == b for a, b in pares) / n
    ca, cb = Counter(a for a, _ in pares), Counter(b for _, b in pares)
    esperado = sum(ca[m] * cb[m] for m in set(ca) | set(cb)) / n ** 2
    return 1.0 if esperado == 1 else (observado - esperado) / (1 - esperado)


def precision(marcas: list[str]) -> tuple[float, float]:
    """(solo 'Sí', 'Sí' + medio punto por 'Parcial') sobre las filas marcadas."""
    n = len(marcas)
    return Counter(marcas)["Sí"] / n, (Counter(marcas)["Sí"] + 0.5 * Counter(marcas)["Parcial"]) / n


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--a", default=str(CARPETA / "revision_bases.xlsx"), help="revisor A (Felipe)")
    p.add_argument("--b", default=str(CARPETA / "revision_bases_claude.xlsx"), help="revisor B (Claude)")
    args = p.parse_args()
    a, b = leer(Path(args.a)), leer(Path(args.b))

    comunes = sorted(i for i in a.keys() & b.keys() if a[i]["¿Correcto?"] in MARCAS and b[i]["¿Correcto?"] in MARCAS)
    sin_marca_a = sum(1 for i in a if a[i]["¿Correcto?"] not in MARCAS)
    print(f"Filas: A={len(a)} (sin marcar {sin_marca_a}) · B={len(b)} · marcadas por ambos: {len(comunes)}")
    if not comunes:
        return
    pares = [(a[i]["¿Correcto?"], b[i]["¿Correcto?"]) for i in comunes]

    print(f"Acuerdo simple: {sum(x == y for x, y in pares) / len(pares):.0%}")
    print(f"Kappa de Cohen: {kappa(pares):.2f}")
    print("Acuerdo Sí vs. no-Sí (binario): "
          f"{sum((x == 'Sí') == (y == 'Sí') for x, y in pares) / len(pares):.0%} · "
          f"kappa {kappa([(x == 'Sí', y == 'Sí') for x, y in pares]):.2f}")

    print("\nMatriz (filas A, columnas B):")
    print(" " * 9 + "".join(f"{m:>9}" for m in MARCAS))
    for ma in MARCAS:
        print(f"{ma:>9}" + "".join(f"{sum(1 for x, y in pares if x == ma and y == mb):>9}" for mb in MARCAS))

    for nombre, lado in (("A", 0), ("B", 1)):
        estricta, con_parcial = precision([par[lado] for par in pares])
        print(f"Precisión según {nombre}: {estricta:.0%} (con parciales a medias: {con_parcial:.0%})")

    print("\nPor nivel de verificación (precisión estricta A / B):")
    for nivel in sorted({a[i].get("Nivel") or "" for i in comunes}):
        ids = [i for i in comunes if (a[i].get("Nivel") or "") == nivel]
        pa = precision([a[i]["¿Correcto?"] for i in ids])[0]
        pb = precision([b[i]["¿Correcto?"] for i in ids])[0]
        print(f"  {nivel:<14} n={len(ids):>3}  A {pa:.0%} · B {pb:.0%}")

    desacuerdos = [i for i in comunes if a[i]["¿Correcto?"] != b[i]["¿Correcto?"]]
    print(f"\nDesacuerdos ({len(desacuerdos)}):")
    for i in desacuerdos:
        r = a[i]
        print(f"  #{i} {r.get('Código')} p.{r.get('Pág.')} [{r.get('Nivel')}] A={a[i]['¿Correcto?']} B={b[i]['¿Correcto?']}"
              f" · {str(r.get('Descripción del radar'))[:80]}")
        for lado, rev in (("A", a), ("B", b)):
            if rev[i].get("Comentario"):
                print(f"      {lado}: {str(rev[i]['Comentario'])[:110]}")


if __name__ == "__main__":
    main()
