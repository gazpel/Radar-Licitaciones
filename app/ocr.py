"""OCR de bases escaneadas: convierte en texto las páginas que son solo imagen.

Caso real (13/12/2026): las bases de la única licitación de colchones activa (3416-109-LE26) eran un
escaneo de 29 páginas sin texto. Sin OCR, el radar las rechazaba ("puede ser un documento escaneado").

Cómo funciona:
1. pypdfium2 dibuja cada página sin texto como imagen (escala 1,5 ≈ 110 ppp, suficiente para letra de bases).
2. GLM-OCR (modelo de 0,9B especializado en documentos, en Ollama) transcribe la imagen; las tablas salen
   en formato Markdown. Medido: ~11 s por página en la GPU del PC.
   (Se probó Gemma 4 E2B, que también lee imágenes: entró en un bucle contando números. No sirve para OCR.)
3. El texto se guarda en <pdf>.ocr.json junto al PDF. app/pdf.leer_paginas lo usa automáticamente, así la
   extracción, la verificación de citas y las preguntas trabajan con el mismo texto.

Límite: las citas de una página con OCR se verifican contra el texto del OCR, no contra el PDF original.
Si el OCR leyó mal un número, la verificación no lo detecta: el panel lo advierte.
"""
import base64
import io
import json
import time
from pathlib import Path

import httpx
import pypdfium2 as pdfium

from app.config import settings

ESCALA = 1.5
INSTRUCCION = "Text Recognition:"  # la que indica GLM-OCR para transcribir texto


def ruta_cache(ruta_pdf: str | Path) -> Path:
    return Path(f"{ruta_pdf}.ocr.json")


def activo() -> bool:
    return bool(settings.ocr_modelo)


def _imagen_png(documento, numero: int) -> bytes:
    imagen = documento[numero - 1].render(scale=ESCALA).to_pil().convert("L")  # escala de grises: más liviana
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return salida.getvalue()


def transcribir(png: bytes, intentos: int = 2) -> str:
    """Transcribe una página. Si Ollama está ocupado con otras lecturas, la petición espera en su cola:
    por eso el plazo es largo (15 min) y hay un reintento (caso visto el 13/12/2026 con 3 lecturas a la vez)."""
    for intento in range(intentos):
        try:
            r = httpx.post(f"{settings.ollama_url}/api/chat", timeout=httpx.Timeout(900, connect=10), json={
                "model": settings.ocr_modelo, "stream": False,
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 4000},
                "keep_alive": settings.llm_keep_alive_minutos * 60,
                "messages": [{"role": "user", "content": INSTRUCCION, "images": [base64.b64encode(png).decode()]}]})
            r.raise_for_status()
            return r.json()["message"]["content"].strip()
        except httpx.TimeoutException:
            if intento == intentos - 1:
                raise


def ocr_paginas(ruta_pdf: str | Path, numeros: list[int], al_avanzar=None, transcriptor=None) -> dict[int, str]:
    """Transcribe esas páginas (desde 1) y guarda el resultado en el caché junto al PDF."""
    transcriptor = transcriptor or transcribir
    cache = ruta_cache(ruta_pdf)
    textos = {int(k): v for k, v in json.loads(cache.read_text(encoding="utf-8")).items()} if cache.exists() else {}
    documento = pdfium.PdfDocument(str(ruta_pdf))
    try:
        inicio = time.time()
        for i, numero in enumerate(numeros, start=1):
            if al_avanzar:
                al_avanzar(i, len(numeros), numero, time.time() - inicio)
            if numero in textos:
                continue
            textos[numero] = transcriptor(_imagen_png(documento, numero))
            cache.write_text(json.dumps(textos, ensure_ascii=False, indent=1), encoding="utf-8")  # avanza por página
    finally:
        documento.close()
    return textos


def paginas_con_ocr(ruta_pdf: str | Path) -> set[int]:
    cache = ruta_cache(ruta_pdf)
    return {int(k) for k in json.loads(cache.read_text(encoding="utf-8"))} if cache.exists() else set()
