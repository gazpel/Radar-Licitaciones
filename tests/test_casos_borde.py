"""Casos borde del Sprint 8: qué hace el radar cuando falla algo que no controla (Ollama, la API) o la entrada es rara."""
import httpx
import pytest

from app import mercadopublico, tareas
from app.config import settings
from tests.test_panel import cliente, con_datos  # noqa: F401 (fixtures del panel)


def test_api_de_mercado_publico_caida_da_un_error_claro_sin_el_ticket(monkeypatch):
    monkeypatch.setattr(settings, "mp_ticket", "TICKET-SECRETO")
    monkeypatch.setattr(settings, "mp_pausa", 0)
    intentos = []

    def caida(*args, **kwargs):
        intentos.append(1)
        raise httpx.ConnectError("[WinError 10061] https://api.mercadopublico.cl/...?ticket=TICKET-SECRETO")

    monkeypatch.setattr(mercadopublico.httpx, "get", caida)
    with pytest.raises(mercadopublico.ErrorAPI) as error:
        mercadopublico.detalle("1-1-LE26")
    assert len(intentos) == mercadopublico.REINTENTOS  # reintenta antes de rendirse
    assert "sin respuesta" in str(error.value) and "TICKET-SECRETO" not in str(error.value)


def test_buscar_un_codigo_con_la_api_caida_avisa_en_el_panel(cliente, monkeypatch):
    from app import bases

    class APICaida:
        def detalle(self, codigo):
            raise mercadopublico.ErrorAPI("La API de Mercado Público falló (sin respuesta (ConnectError))")

    monkeypatch.setattr(bases, "mercadopublico", APICaida())
    r = cliente.get("/?q=9999-3-LE26")
    assert r.status_code == 200 and "La API de Mercado Público falló" in r.text


@pytest.mark.parametrize("error, esperado", [
    (ConnectionError("Failed to connect to Ollama. Please check that Ollama is downloaded, running and accessible."),
     "Revisa que Ollama esté abierto"),
    (httpx.ConnectError("[WinError 10061] No se puede establecer una conexión"), "Revisa que Ollama esté abierto"),
    (httpx.ReadTimeout("timed out"), "tardó demasiado"),
    (Exception('model "granite4.2:8b" not found, try pulling it first'), "ollama pull"),
    (ValueError("Escribe una pregunta un poco más larga"), "Escribe una pregunta un poco más larga"),
])
def test_errores_tecnicos_se_explican_en_palabras_simples(error, esperado):
    assert esperado in tareas.mensaje_de_error(error)


def test_pregunta_con_ollama_apagado_no_rompe_el_panel(monkeypatch):
    from app import rag

    def ollama_apagado(*args, **kwargs):
        raise ConnectionError("Failed to connect to Ollama. Please check that Ollama is downloaded and running.")

    monkeypatch.setattr(rag, "preguntar", ollama_apagado)
    tareas.iniciar("1-9-LE26", "Pregunta: «¿plazo?»", "Buscando respuesta")
    tareas.responder_pregunta("1-9-LE26", "¿Cuál es el plazo?")
    estado = tareas.estado("1-9-LE26")
    assert estado.terminada and "Revisa que Ollama esté abierto" in estado.error
