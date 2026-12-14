"""Pruebas de la carga asistida de bases (app/bases.py), con un extractor falso (sin LLM)."""
import pytest
from pypdf import PdfWriter

from app import bases
from app.bases import PDFSinTexto, hallazgos_vigentes, procesar_bases
from app.extraccion import Hallazgo, Tipo
from app.verificacion import Nivel
from tests.conftest import APIFalsa, detalle

PDF_SINTETICO = "data/bases/prueba_sintetica.pdf"


def extractor_falso(paginas, al_avanzar=None, modelo=None, think=None, al_hallar=None):
    bloques = [
        [Hallazgo(tipo=Tipo.plazo, descripcion="Cierre", pagina=1, cita="x" * 20, nivel=Nivel.textual, confiable=True)],
        [Hallazgo(tipo=Tipo.garantia, descripcion="Garantía", pagina=2, cita="y" * 20, nivel=Nivel.sin_respaldo)],
    ]
    for bloque in bloques:  # como el real: avisa cada bloque apenas termina
        if al_hallar:
            al_hallar(bloque)
    return [h for b in bloques for h in b]


@pytest.fixture(autouse=True)
def carpeta_temporal(tmp_path, monkeypatch):
    monkeypatch.setattr(bases, "CARPETA_BASES", tmp_path / "bases")


def test_guarda_extraccion_y_hallazgos(sesion):
    api = APIFalsa([detalle("1-1-LE26", "Colchones")])
    extraccion, _ = procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="falso", api=api,
                                   extractor=extractor_falso)
    guardados = hallazgos_vigentes(sesion, "1-1-LE26")
    assert extraccion.paginas == 4
    assert extraccion.archivo.endswith("1-1-LE26.pdf")
    assert {h.nivel for h in guardados} == {"textual", "sin_respaldo"}


def test_licitacion_que_no_estaba_se_agrega_desde_la_api(sesion):
    api = APIFalsa([detalle("2-2-LE26", "Colchones")])
    procesar_bases(sesion, "2-2-LE26", PDF_SINTETICO, modelo="falso", api=api, extractor=extractor_falso)
    from app.db import Licitacion
    assert "agregada a mano" in sesion.get(Licitacion, "2-2-LE26").motivos[0]


def test_vigentes_son_los_de_la_ultima_lectura(sesion):
    api = APIFalsa([detalle("1-1-LE26", "Colchones")])
    procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="a", api=api, extractor=extractor_falso)
    procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="b", api=api,
                   extractor=lambda *a, **k: extractor_falso(*a)[:1])
    assert len(hallazgos_vigentes(sesion, "1-1-LE26")) == 1


def test_pdf_sin_texto_se_rechaza(sesion, tmp_path):
    vacio = tmp_path / "escaneado.pdf"
    escritor = PdfWriter()
    escritor.add_blank_page(width=600, height=800)
    escritor.write(vacio)
    api = APIFalsa([detalle("1-1-LE26", "Colchones")])
    with pytest.raises(PDFSinTexto):
        procesar_bases(sesion, "1-1-LE26", vacio, modelo="falso", api=api, extractor=extractor_falso)


def test_pdf_escaneado_se_lee_con_ocr(sesion, tmp_path, monkeypatch):
    """Caso real del 13/12/2026 (3416-109-LE26): bases escaneadas. Con OCR activo, se transcriben y se leen."""
    from app.config import settings
    from app.pdf import leer_paginas
    monkeypatch.setattr(settings, "ocr_modelo", "ocr-falso")
    escaneado = tmp_path / "escaneado.pdf"
    escritor = PdfWriter()
    for _ in range(2):
        escritor.add_blank_page(width=600, height=800)
    escritor.write(escaneado)
    transcritas = []

    def transcriptor(png):
        transcritas.append(png[:8])
        return "Garantía de seriedad de la oferta por $500.000, con vigencia de 60 días corridos. " * 2

    extraccion, _ = procesar_bases(sesion, "1-1-LE26", escaneado, modelo="falso",
                                   api=APIFalsa([detalle("1-1-LE26", "Colchones")]), extractor=extractor_falso,
                                   transcriptor=transcriptor)
    assert len(transcritas) == 2 and transcritas[0].startswith(b"\x89PNG")  # cada página va como imagen PNG
    assert extraccion.paginas_ocr == 2
    assert "Garantía de seriedad" in leer_paginas(extraccion.archivo)[1]  # el RAG y la verificación ven el OCR

    # Si se carga otro PDF para la misma licitación, el OCR anterior no se mezcla
    procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="falso",
                   api=APIFalsa([detalle("1-1-LE26", "Colchones")]), extractor=extractor_falso,
                   transcriptor=transcriptor)
    assert "Garantía de seriedad de la oferta por $500.000" not in leer_paginas(extraccion.archivo)[1]


def test_los_datos_se_guardan_a_medida_que_salen(sesion):
    api = APIFalsa([detalle("1-1-LE26", "Colchones")])
    vistos = []

    def extractor_que_mira(paginas, al_avanzar=None, modelo=None, think=None, al_hallar=None):
        def mirar(hallazgos):
            al_hallar(hallazgos)
            en_la_base = hallazgos_vigentes(sesion, "1-1-LE26")
            vistos.append((len(en_la_base), bases.ultima_extraccion(sesion, "1-1-LE26").en_curso))
        return extractor_falso(paginas, al_hallar=mirar)

    extraccion, _ = procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="falso", api=api,
                                   extractor=extractor_que_mira)
    assert vistos == [(1, True), (2, True)]  # el panel ya los ve mientras sigue leyendo
    assert extraccion.en_curso is False


def test_si_la_lectura_falla_queda_la_anterior(sesion):
    api = APIFalsa([detalle("1-1-LE26", "Colchones")])
    primera, _ = procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="falso", api=api,
                                extractor=extractor_falso)

    def falla_a_mitad(paginas, al_avanzar=None, modelo=None, think=None, al_hallar=None):
        al_hallar(extractor_falso(paginas)[:1])
        raise ConnectionError("Ollama se cayó")

    with pytest.raises(ConnectionError):
        procesar_bases(sesion, "1-1-LE26", PDF_SINTETICO, modelo="falso", api=api, extractor=falla_a_mitad)
    assert bases.ultima_extraccion(sesion, "1-1-LE26").id == primera.id
    assert len(hallazgos_vigentes(sesion, "1-1-LE26")) == 2
