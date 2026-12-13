"""Pruebas de los avisos por correo (HU-09). No se envía nada: el envío se reemplaza por una lista."""
import smtplib
from datetime import datetime, timedelta

import pytest

from app import correo
from app.config import settings
from app.db import Extraccion, HallazgoGuardado, Licitacion

AHORA = datetime(2026, 12, 7, 9, 0)


def licitacion(codigo, horas_para_cierre, puntaje=4, nombre=None):
    return Licitacion(codigo=codigo, nombre=nombre or f"Colchones {codigo}", organismo="Municipalidad",
                      region="Biobío", fecha_cierre=AHORA + timedelta(hours=horas_para_cierre), puntaje=puntaje,
                      primera_vez=AHORA - timedelta(days=5), url_ficha=f"https://ejemplo.cl/{codigo}")


@pytest.fixture(autouse=True)
def configuracion(monkeypatch):
    monkeypatch.setattr(settings, "smtp_usuario", "radar@ejemplo.cl")
    monkeypatch.setattr(settings, "smtp_clave", "clave-de-prueba")
    monkeypatch.setattr(settings, "correo_destino", "")
    monkeypatch.setattr(settings, "aviso_dias", "3,1")


class Buzon:
    """Reemplaza al envío SMTP: guarda los mensajes. Puede fallar a propósito."""

    def __init__(self, falla=None):
        self.mensajes, self.falla = [], falla

    def __call__(self, mensaje):
        if self.falla:
            raise self.falla
        self.mensajes.append(mensaje)

    @property
    def asuntos(self):
        return [m["Subject"] for m in self.mensajes]


@pytest.fixture
def con_licitaciones(sesion):
    sesion.add(licitacion("A-1-LE26", horas_para_cierre=60))  # 2,5 días: hito de 3 días
    sesion.add(licitacion("B-2-LE26", horas_para_cierre=20))  # menos de 1 día: solo el hito de 1 día
    sesion.add(licitacion("C-3-LE26", horas_para_cierre=24 * 10))  # falta mucho
    sesion.add(licitacion("D-4-LE26", horas_para_cierre=30, puntaje=2))  # puntaje bajo y sin bases: no interesa
    sesion.add(licitacion("E-5-LE26", horas_para_cierre=-5))  # ya cerró
    sesion.commit()
    return sesion


def test_dias_de_aviso_ignora_valores_invalidos(monkeypatch):
    monkeypatch.setattr(settings, "aviso_dias", "3, x,1,0,-2,3")
    assert correo.dias_de_aviso() == [1, 3]


def test_avisa_solo_las_que_interesan_y_el_hito_mas_cercano(con_licitaciones):
    pendientes = correo.avisos_de_cierre(con_licitaciones, AHORA)
    assert [(a.licitacion.codigo, a.dias) for a in pendientes] == [("B-2-LE26", 1), ("A-1-LE26", 3)]


def test_puntaje_bajo_con_bases_leidas_si_se_avisa(con_licitaciones):
    con_licitaciones.add(Extraccion(licitacion_codigo="D-4-LE26", archivo="x.pdf", paginas=1, modelo="m", segundos=1))
    con_licitaciones.commit()
    assert "D-4-LE26" in {a.licitacion.codigo for a in correo.avisos_de_cierre(con_licitaciones, AHORA)}


def test_no_repite_avisos_ni_el_resumen(con_licitaciones):
    buzon = Buzon()
    r = correo.enviar_pendientes(con_licitaciones, AHORA, enviar=buzon)
    assert len(r.enviados) == 3 and not r.fallidos  # 2 avisos + el resumen
    assert any(a.startswith("[Radar] Resumen del 07/12") for a in buzon.asuntos)

    r = correo.enviar_pendientes(con_licitaciones, AHORA + timedelta(hours=2), enviar=buzon)
    assert not r.enviados and len(buzon.mensajes) == 3

    # Un día después: la A llega al hito de 1 día y corresponde un resumen nuevo
    r = correo.enviar_pendientes(con_licitaciones, AHORA + timedelta(hours=36), enviar=buzon)
    assert sorted(a.clave for a in r.enviados) == ["cierre-1d:A-1-LE26", "resumen:2026-12-08"]


def test_si_falla_se_anota_y_se_reintenta(con_licitaciones):
    falla = Buzon(falla=smtplib.SMTPAuthenticationError(535, b"bad"))
    r = correo.enviar_pendientes(con_licitaciones, AHORA, enviar=falla)
    assert not r.enviados and len(r.fallidos) == 3
    assert r.fallidos[0].error == "usuario o contraseña rechazados"
    assert "fallaron" in str(r)

    buzon = Buzon()  # se arregló la conexión: se envían todos
    r = correo.enviar_pendientes(con_licitaciones, AHORA + timedelta(minutes=5), enviar=buzon)
    assert len(r.enviados) == 3


def test_sin_configurar_no_envia_nada(con_licitaciones, monkeypatch):
    monkeypatch.setattr(settings, "smtp_clave", "")
    r = correo.enviar_pendientes(con_licitaciones, AHORA)
    assert not r.configurado and "no configurado" in str(r)
    assert correo.historial(con_licitaciones) == []


def test_el_aviso_recuerda_solo_datos_verificados(con_licitaciones):
    extraccion = Extraccion(licitacion_codigo="A-1-LE26", archivo="x.pdf", paginas=3, modelo="m", segundos=1)
    con_licitaciones.add(extraccion)
    con_licitaciones.commit()
    for tipo, descripcion, nivel in [("garantia", "Boleta de seriedad de la oferta", "textual"),
                                     ("documento", "Declaración jurada simple", "aproximada"),
                                     ("plazo", "Plazo inventado", "sin_respaldo"),
                                     ("criterio_evaluacion", "Precio 60%", "textual")]:
        con_licitaciones.add(HallazgoGuardado(extraccion_id=extraccion.id, licitacion_codigo="A-1-LE26", tipo=tipo,
                                              descripcion=descripcion, pagina=2, cita="...", nivel=nivel))
    con_licitaciones.commit()
    aviso = next(a for a in correo.avisos_de_cierre(con_licitaciones, AHORA) if a.licitacion.codigo == "A-1-LE26")
    texto = correo.correo_cierre(con_licitaciones, aviso, AHORA).get_body("plain").get_content()
    assert "✅ Boleta de seriedad de la oferta (pág. 2)" in texto
    assert "🟡 Declaración jurada simple" in texto
    assert "Plazo inventado" not in texto and "Precio 60%" not in texto
    assert "quedan 2 días" in texto


def test_nombres_raros_no_rompen_el_correo(sesion):
    """Un nombre con saltos de línea o HTML (viene de la API) no inyecta cabeceras ni código."""
    sesion.add(licitacion("F-6-LE26", horas_para_cierre=10,
                          nombre="Colchones\r\nBcc: otro@ejemplo.cl <script>alert(1)</script>"))
    sesion.commit()
    buzon = Buzon()
    correo.enviar_pendientes(sesion, AHORA, enviar=buzon, resumen=False)
    mensaje = buzon.mensajes[0]
    assert "\n" not in mensaje["Subject"] and mensaje["Bcc"] is None
    assert "<script>" not in mensaje.get_body("html").get_content()
    assert mensaje["To"] == "radar@ejemplo.cl"
