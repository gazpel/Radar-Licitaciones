"""Opción A de la carga de bases: tomar el PDF desde la carpeta de descargas del navegador.

PROVISORIO: BUSCAR UNA MEJOR SOLUCIÓN. La persona igual tiene que abrir la ficha y descargar el
archivo, porque Mercado Público protege los adjuntos con reCAPTCHA y no se debe saltar. Esto solo
le ahorra subir el archivo a mano. Una solución de fondo sería un acceso autorizado por ChileCompra
a los adjuntos (opción C, a conversar con ellos).

Cómo funciona:
1. El panel abre la ficha con /licitacion/<código>/ficha-mp y anota la hora: desde ahí "espera"
   las bases de esa licitación (máximo ESPERA_MAXIMA).
2. Mientras espera, un hilo revisa la carpeta de descargas cada CADA_CUANTO segundos y busca PDF
   nuevos (o PDF dentro de un ZIP). No depende de que la página del panel esté abierta.
3. Si un solo PDF menciona el código de la licitación y parece ser las bases, se lee solo.
   Si hay dudas (varios archivos, anexos, sin código), el panel los muestra y la persona elige.
"""
import threading
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from pypdf import PdfReader

from app.config import settings
from app.texto import normalizar

ESPERA_MAXIMA = timedelta(minutes=30)
CADA_CUANTO = 3  # segundos entre revisiones de la carpeta
TAMANO_MAXIMO = 20 * 1024 * 1024  # el mismo límite que la carga manual
CARPETA_ZIP = Path("data/descargas")  # donde se extraen los PDF que vienen dentro de un ZIP
PAGINAS_A_REVISAR = 3  # para ver si menciona el código y si son las bases basta con el comienzo
# Frases que indican que el PDF son las bases (sin tildes ni mayúsculas). Muchas bases son la resolución
# que las aprueba: "apruébense las bases de licitación". Los anexos también pueden nombrarlas; por eso,
# si más de un PDF calza, se le pregunta a la persona.
RESOLUCION = ("aprueba", "resolucion", "exenta", "decreto")  # en el nombre: la resolución, no las bases
FRASES_DE_BASES = ("bases administrativas", "bases de licitacion", "bases tecnicas", "bases generales",
                   "bases especiales", "aprueba bases", "apruebense las bases", "apruebanse las bases")


@dataclass
class Candidato:
    ruta: Path
    nombre: str  # como se muestra: "archivo.pdf" o "comprimido.zip › archivo.pdf"
    fecha: datetime
    tamano: int
    menciona_codigo: bool
    parece_bases: bool

    @property
    def origen(self) -> str:
        """El ZIP del que salió (o el mismo archivo si no venía comprimido)."""
        return self.nombre.split(" › ")[0]

    @property
    def nombre_de_bases(self) -> bool:
        """El archivo se llama "Bases..." y no es la resolución que las aprueba (caso real, 13/12/2026)."""
        nombre = normalizar(self.nombre.split(" › ")[-1])
        return "bases" in nombre and not any(p in nombre for p in RESOLUCION)


_esperando: dict[str, datetime] = {}  # código -> desde cuándo se esperan sus bases (en memoria)
_candado = threading.Lock()


def esperar(codigo: str, ahora: datetime | None = None) -> datetime:
    with _candado:
        _esperando[codigo] = ahora or datetime.now()
        return _esperando[codigo]


def dejar_de_esperar(codigo: str) -> None:
    with _candado:
        _esperando.pop(codigo, None)


def reclamar(codigo: str, desde: datetime | None = None) -> bool:
    """Deja de esperar y devuelve True solo a quien llegó primero (el hilo o la página del panel).

    Evita que las mismas bases se lean dos veces si el hilo y la página las encuentran a la vez.
    Con `desde`, solo reclama si la espera sigue siendo esa (no una más nueva).
    """
    with _candado:
        if codigo not in _esperando or (desde is not None and _esperando[codigo] != desde):
            return False
        del _esperando[codigo]
        return True


def vigilar(codigo: str, al_encontrar, cada: float = CADA_CUANTO) -> threading.Thread:
    """Revisa la carpeta en un hilo mientras se esperen las bases; si encuentra una elección segura,
    llama a al_encontrar(candidato). Si se vuelve a abrir la ficha (otra espera), este hilo termina."""
    desde = _esperando.get(codigo)

    def bucle():
        while desde is not None and esperando_desde(codigo) == desde:
            try:
                elegido = eleccion_automatica(candidatos(codigo, desde))
            except Exception:  # p. ej. un archivo bloqueado mientras se descarga: se reintenta
                elegido = None
            if elegido and reclamar(codigo, desde):
                al_encontrar(elegido)
                return
            time.sleep(cada)

    hilo = threading.Thread(target=bucle, daemon=True)
    hilo.start()
    return hilo


def esperando_desde(codigo: str, ahora: datetime | None = None) -> datetime | None:
    desde = _esperando.get(codigo)
    if desde is not None and (ahora or datetime.now()) - desde > ESPERA_MAXIMA:
        dejar_de_esperar(codigo)
        return None
    return desde


def carpeta() -> Path:
    return Path(settings.carpeta_descargas) if settings.carpeta_descargas else Path.home() / "Downloads"


def _primeras_paginas(ruta: Path) -> str:
    lector = PdfReader(str(ruta))
    return "\n".join((p.extract_text() or "") for p in lector.pages[:PAGINAS_A_REVISAR])


def _extraer_zip(ruta: Path) -> list[tuple[Path, str]]:
    """Copia los PDF del ZIP a data/descargas/<nombre del zip>/ (solo el nombre, sin carpetas internas)."""
    destino = CARPETA_ZIP / ruta.stem
    salida = []
    with zipfile.ZipFile(ruta) as comprimido:
        for miembro in comprimido.infolist():
            nombre = Path(miembro.filename).name  # descarta rutas como ../../ (ataque "zip slip")
            if not nombre.lower().endswith(".pdf") or miembro.file_size > TAMANO_MAXIMO:
                continue
            destino.mkdir(parents=True, exist_ok=True)
            archivo = destino / nombre
            if not archivo.exists() or archivo.stat().st_size != miembro.file_size:  # el panel revisa seguido
                archivo.write_bytes(comprimido.read(miembro))
            salida.append((archivo, f"{ruta.name} › {nombre}"))
    return salida


def candidatos(codigo: str, desde: datetime, en: Path | None = None, leer=None) -> list[Candidato]:
    """PDF descargados desde `desde`, ordenados: primero los que mencionan el código y parecen bases."""
    en = en or carpeta()
    leer = leer or _primeras_paginas
    if not en.is_dir():
        return []
    encontrados: list[tuple[Path, str, datetime]] = []
    for archivo in en.iterdir():
        sufijo = archivo.suffix.lower()
        if not archivo.is_file() or sufijo not in (".pdf", ".zip"):
            continue  # los .crdownload / .part son descargas que aún no terminan
        fecha = datetime.fromtimestamp(archivo.stat().st_mtime)
        if fecha < desde:
            continue
        if sufijo == ".zip":
            try:
                encontrados += [(r, n, fecha) for r, n in _extraer_zip(archivo)]
            except zipfile.BadZipFile:
                continue
        else:
            encontrados.append((archivo, archivo.name, fecha))

    resultado = []
    for ruta, nombre, fecha in encontrados:
        tamano = ruta.stat().st_size
        if tamano == 0 or tamano > TAMANO_MAXIMO:
            continue
        try:
            texto = leer(ruta)
        except Exception:  # PDF dañado o protegido: no es candidato
            continue
        resultado.append(Candidato(
            ruta=ruta, nombre=nombre, fecha=fecha, tamano=tamano,
            menciona_codigo=codigo.upper() in texto.upper().replace(" ", ""),
            parece_bases="bases" in normalizar(nombre) or any(f in normalizar(texto) for f in FRASES_DE_BASES),
        ))
    resultado.sort(key=lambda c: (not (c.menciona_codigo or c.nombre_de_bases), not c.nombre_de_bases,
                                  not c.parece_bases, -c.fecha.timestamp()))
    return resultado


def eleccion_automatica(cands: list[Candidato]) -> Candidato | None:
    """Solo elige si no hay dudas: un único PDF que menciona el código y parece ser las bases, sin otro
    archivo de la misma descarga que también parezca bases.

    Caso real (13/12/2026, 1208129-11-LP26): el ZIP traía la resolución que aprueba las bases (menciona el
    código) y "2-Bases.pdf" (no lo menciona en sus primeras páginas). Se elegía la resolución, de 4 páginas.
    """
    seguros = [c for c in cands if c.menciona_codigo and c.parece_bases]
    if len(seguros) != 1:
        return None
    elegido = seguros[0]
    otros = [c for c in cands if c is not elegido and c.origen == elegido.origen and c.parece_bases]
    return None if otros else elegido
