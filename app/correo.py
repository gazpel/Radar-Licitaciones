"""Avisos por correo (HU-09) y resumen diario por correo (HU-06).

Después de cada revisión de Mercado Público (la ingesta diaria o el botón del panel) se llama a
`enviar_pendientes`, que envía:

1. Avisos antes del cierre: para cada licitación abierta que le interesa a la empresa (puntaje 3 o más,
   o con las bases ya leídas), un correo cuando faltan AVISO_DIAS días (por defecto 3 y 1). Si ya se
   leyeron las bases, el correo recuerda los plazos, garantías y documentos VERIFICADOS, con su página.
2. El resumen del día (el mismo de la página de inicio), una vez al día.

Cada envío se anota en la tabla Aviso con una clave ("cierre-3d:<código>", "resumen:2026-12-07"):
así un aviso no se repite aunque la revisión corra varias veces. Si el envío falla, se anota como
fallido y se reintenta en la siguiente revisión.

El envío usa SMTP con STARTTLS (cifrado). Con Gmail se necesita una "contraseña de aplicación".
"""
import html
import smtplib
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import make_msgid

from sqlmodel import Session, select

from app.bases import hallazgos_vigentes
from app.config import settings
from app.conveniencia import PUNTAJE_PARA_BASES
from app.db import Aviso, Licitacion
from app.resumen import DIAS_ALERTA, resumen_del_dia, resumen_texto
from app.verificacion import ICONO, Nivel

TIPOS_A_RECORDAR = {"plazo": "Plazos", "garantia": "Garantías", "documento": "Documentos a presentar"}
MAXIMO_POR_TIPO = 5


def configurado() -> bool:
    return bool(settings.smtp_usuario and settings.smtp_clave)


def destinatario() -> str:
    return settings.correo_destino or settings.smtp_usuario


def dias_de_aviso() -> list[int]:
    """AVISO_DIAS="3,1" -> [1, 3] (de menor a mayor). Valores inválidos se ignoran."""
    dias = {int(d) for d in settings.aviso_dias.replace(" ", "").split(",") if d.isdigit() and int(d) > 0}
    return sorted(dias)


def _una_linea(texto: str, largo: int = 90) -> str:
    """Para el asunto: sin saltos de línea (evita inyectar cabeceras) y corto."""
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= largo else texto[: largo - 1] + "…"


# ---------- Qué avisar ----------

@dataclass
class AvisoCierre:
    licitacion: Licitacion
    dias: int  # el hito: "faltan 3 días" o menos
    clave: str


def le_interesa(licitacion: Licitacion, con_bases: set[str]) -> bool:
    """Solo se avisa de las que la empresa podría postular: buen puntaje o bases ya leídas."""
    return licitacion.codigo in con_bases or (licitacion.puntaje or 0) >= PUNTAJE_PARA_BASES


def avisos_de_cierre(s: Session, ahora: datetime | None = None) -> list[AvisoCierre]:
    """Las licitaciones que llegaron a un hito (faltan ≤ N días) y aún no tienen ese aviso enviado.

    Si a una le corresponden dos hitos a la vez (p. ej. se agregó con 1 día para el cierre), se
    avisa solo el más cercano: no tiene sentido mandar "faltan 3 días" y "falta 1 día" juntos.
    """
    ahora = ahora or datetime.now()
    r = resumen_del_dia(s, ahora)
    enviados = set(s.exec(select(Aviso.clave).where(Aviso.enviado == True)))  # noqa: E712
    pendientes = []
    for l in r.abiertas:
        if not le_interesa(l, r.con_bases) or l.fecha_cierre is None:
            continue
        falta = l.fecha_cierre - ahora
        hito = next((d for d in dias_de_aviso() if falta <= timedelta(days=d)), None)
        if hito is None:
            continue
        clave = f"cierre-{hito}d:{l.codigo}"
        if clave not in enviados:
            pendientes.append(AvisoCierre(l, hito, clave))
    return sorted(pendientes, key=lambda a: a.licitacion.fecha_cierre)


# ---------- Armar los correos ----------

def _tiempo_restante(cierre: datetime, ahora: datetime) -> str:
    horas = int((cierre - ahora).total_seconds() // 3600)
    if horas < 24:
        return f"quedan {max(horas, 0)} horas"
    dias = horas // 24
    return "queda 1 día" if dias == 1 else f"quedan {dias} días"


def correo_cierre(s: Session, aviso: AvisoCierre, ahora: datetime | None = None) -> EmailMessage:
    ahora = ahora or datetime.now()
    l = aviso.licitacion
    restante = _tiempo_restante(l.fecha_cierre, ahora)
    enlace = f"{settings.panel_url}/licitacion/{l.codigo}"
    puntaje = f"{l.puntaje}/5" if l.puntaje else "sin puntaje"

    # Lo que conviene tener listo, solo con datos verificados en el PDF (✅ o 🟡)
    hallazgos = [h for h in hallazgos_vigentes(s, l.codigo)
                 if h.tipo in TIPOS_A_RECORDAR and h.nivel in (Nivel.textual.value, Nivel.aproximada.value)]
    por_tipo = {t: [h for h in hallazgos if h.tipo == t][:MAXIMO_POR_TIPO] for t in TIPOS_A_RECORDAR}

    texto = [f"Cierra el {l.fecha_cierre:%d/%m/%Y a las %H:%M} ({restante}).", "",
             f"{l.codigo} · {l.nombre}", f"{l.organismo} · {l.region}", f"Conveniencia: {puntaje}", ""]
    cuerpo = [f"<p><strong>Cierra el {l.fecha_cierre:%d/%m/%Y a las %H:%M}</strong> ({restante}).</p>",
              f"<p><a href=\"{html.escape(enlace)}\">{html.escape(l.nombre)}</a><br>",
              f"<small>{html.escape(l.codigo)} · {html.escape(l.organismo)} · {html.escape(l.region)} · "
              f"conveniencia {html.escape(puntaje)}</small></p>"]
    if l.conveniencia and l.conveniencia.get("resumen"):
        texto += [str(l.conveniencia["resumen"]), ""]
        cuerpo.append(f"<p>{html.escape(str(l.conveniencia['resumen']))}</p>")

    if hallazgos:
        texto.append("Para tener listo (verificado en las bases):")
        cuerpo.append("<p>Para tener listo (verificado en las bases):</p>")
        for tipo, nombre in TIPOS_A_RECORDAR.items():
            if not por_tipo[tipo]:
                continue
            texto.append(f"  {nombre}")
            cuerpo.append(f"<p><strong>{nombre}</strong></p><ul>")
            for h in por_tipo[tipo]:
                icono = ICONO[Nivel(h.nivel)]
                texto.append(f"   {icono} {h.descripcion} (pág. {h.pagina})")
                cuerpo.append(f"<li>{icono} {html.escape(h.descripcion)} <small>(pág. {h.pagina})</small></li>")
            cuerpo.append("</ul>")
        texto.append("")
    else:
        texto += ["Aún no se leen sus bases: descárgalas desde la ficha y cárgalas en el panel.", ""]
        cuerpo.append("<p>Aún no se leen sus bases: descárgalas desde la ficha y cárgalas en el panel.</p>")

    texto += [f"Ver en el panel: {enlace}", f"Ficha en Mercado Público: {l.url_ficha}"]
    cuerpo.append(f"<p><a href=\"{html.escape(enlace)}\">Ver en el panel</a> · "
                  f"<a href=\"{html.escape(l.url_ficha)}\">Ficha en Mercado Público</a></p>")

    asunto = f"[Radar] Cierra en {'1 día' if aviso.dias == 1 else f'{aviso.dias} días'}: {_una_linea(l.nombre, 60)}"
    return _mensaje(asunto, "\n".join(texto), "\n".join(cuerpo))


def correo_resumen(s: Session, ahora: datetime | None = None) -> EmailMessage:
    r = resumen_del_dia(s, ahora)
    texto = resumen_texto(r) + f"\nVer en el panel: {settings.panel_url}/"
    cuerpo = f"<pre style=\"font-family: inherit; white-space: pre-wrap\">{html.escape(resumen_texto(r))}</pre>" \
             f"<p><a href=\"{html.escape(settings.panel_url)}/\">Ver en el panel</a></p>"
    asunto = (f"[Radar] Resumen del {r.fecha:%d/%m}: {len(r.nuevas)} nuevas, "
              f"{len(r.cierran_pronto)} cierran en {DIAS_ALERTA} días")
    return _mensaje(asunto, texto, cuerpo)


def _mensaje(asunto: str, texto: str, cuerpo_html: str) -> EmailMessage:
    """Correo con versión en texto y en HTML (el programa de correo muestra la que pueda)."""
    m = EmailMessage()
    m["Subject"] = _una_linea(asunto, 120)
    m["From"] = f"Radar de Licitaciones <{settings.smtp_usuario}>"
    m["To"] = destinatario()
    m["Message-ID"] = make_msgid(domain="radar-licitaciones")
    m.set_content(texto + "\n\n--\nRadar de Licitaciones (MVP académico). Revisa siempre las bases antes de postular.")
    m.add_alternative(
        f"<div style=\"font-family: Arial, sans-serif; max-width: 640px\">{cuerpo_html}"
        "<hr><small>Radar de Licitaciones (MVP académico). Revisa siempre las bases antes de postular.</small></div>",
        subtype="html")
    return m


# ---------- Enviar ----------

def enviar_smtp(mensaje: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_servidor, settings.smtp_puerto, timeout=30) as smtp:
        smtp.starttls()  # cifra la conexión antes de enviar la contraseña
        smtp.login(settings.smtp_usuario, settings.smtp_clave)
        smtp.send_message(mensaje)


def _enviar_y_anotar(s: Session, clave: str, mensaje: EmailMessage, codigo: str | None, enviar) -> Aviso:
    try:
        enviar(mensaje)
        aviso = Aviso(clave=clave, licitacion_codigo=codigo, destinatario=mensaje["To"],
                      asunto=mensaje["Subject"], enviado=True)
    except Exception as error:  # sin internet, clave mal escrita, etc.: se anota y se reintenta después
        detalle = "usuario o contraseña rechazados" if isinstance(error, smtplib.SMTPAuthenticationError) else str(error)
        aviso = Aviso(clave=clave, licitacion_codigo=codigo, destinatario=mensaje["To"],
                      asunto=mensaje["Subject"], enviado=False, error=detalle[:300])
    s.add(aviso)
    s.commit()
    s.refresh(aviso)
    return aviso


@dataclass
class ResultadoEnvio:
    enviados: list[Aviso]
    fallidos: list[Aviso]
    configurado: bool = True

    def __str__(self) -> str:
        if not self.configurado:
            return "Correo no configurado (falta SMTP_USUARIO o SMTP_CLAVE en el .env): no se envió nada"
        if not self.enviados and not self.fallidos:
            return "Sin avisos pendientes"
        texto = f"{len(self.enviados)} correos enviados"
        return texto + (f", {len(self.fallidos)} fallaron ({self.fallidos[0].error})" if self.fallidos else "")


def enviar_pendientes(s: Session, ahora: datetime | None = None, enviar=None, resumen: bool = True) -> ResultadoEnvio:
    """Envía los avisos de cierre pendientes y, si no se ha enviado hoy, el resumen del día.

    `enviar` permite reemplazar el envío real (las pruebas lo usan para no mandar correos).
    """
    if enviar is None:
        if not configurado():
            return ResultadoEnvio([], [], configurado=False)
        enviar = enviar_smtp
    ahora = ahora or datetime.now()
    resultados = [_enviar_y_anotar(s, a.clave, correo_cierre(s, a, ahora), a.licitacion.codigo, enviar)
                  for a in avisos_de_cierre(s, ahora)]
    clave_resumen = f"resumen:{ahora:%Y-%m-%d}"
    ya_enviado = s.exec(select(Aviso).where(Aviso.clave == clave_resumen, Aviso.enviado == True)).first()  # noqa: E712
    if resumen and ya_enviado is None:
        resultados.append(_enviar_y_anotar(s, clave_resumen, correo_resumen(s, ahora), None, enviar))
    return ResultadoEnvio([a for a in resultados if a.enviado], [a for a in resultados if not a.enviado])


def enviar_prueba(s: Session, enviar=None) -> Aviso:
    """Correo de prueba desde el panel, para comprobar la configuración."""
    mensaje = _mensaje("[Radar] Correo de prueba",
                       "Si lees esto, el Radar de Licitaciones puede enviarte avisos.",
                       "<p>Si lees esto, el Radar de Licitaciones puede enviarte avisos.</p>")
    return _enviar_y_anotar(s, f"prueba:{datetime.now():%Y-%m-%d %H:%M:%S}", mensaje, None, enviar or enviar_smtp)


def historial(s: Session, limite: int = 30) -> list[Aviso]:
    return list(s.exec(select(Aviso).order_by(Aviso.id.desc()).limit(limite)))
