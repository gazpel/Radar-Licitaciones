from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    mp_ticket: str = ""
    # Segundos de espera entre consultas a la API (evita el error 429)
    mp_pausa: float = 1.0
    db_url: str = "sqlite:///data/radar.db"
    # 127.0.0.1 y no "localhost": en Windows, "localhost" agrega ~2 s a cada llamada (medido el 18/11/2026)
    ollama_url: str = "http://127.0.0.1:11434"
    # Modelo por defecto: IBM Granite 4.2 8B (el mejor en el puntaje de conveniencia, comparación del 14/11/2026).
    # Alternativas probadas: "mistral" (citas más precisas) y "gemma4:e2b" (más rápido); con ellas LLM_THINK va vacío.
    llm_model: str = "granite4.2:8b"
    llm_num_ctx: int = 8192
    # Tope de tokens de la respuesta. Entrada + respuesta deben caber en llm_num_ctx:
    # si no, Ollama descarta texto y puede no terminar nunca.
    llm_num_predict: int = 4000
    # Modelo de embeddings (multilingüe, para la búsqueda semántica)
    embed_model: str = "granite-embedding:278m"
    # Cuánto tiempo deja Ollama los modelos cargados en la GPU después de usarlos (por defecto de Ollama: 5m).
    # Con 30, una pregunta después de un rato sin uso no paga la carga del modelo (~15-20 s extra).
    llm_keep_alive_minutos: int = 30
    # Etapa 1b (rescatar por significado nombres sin palabras clave). Desactivada: medido el 14/11/2026,
    # con títulos cortos el modelo no distingue el rubro (habría que aceptar >1.200 candidatas para no
    # perder ninguna de las 6 de colchones, que las palabras clave ya encuentran todas).
    busqueda_semantica: bool = False
    similitud_minima: float = 0.80
    # Modelos con razonamiento (Granite 4.2): false lo desactiva y reduce el tiempo a la mitad.
    # Vacío = no se envía (para modelos sin razonamiento, como mistral o gemma4:e2b).
    llm_think: bool | None = False
    # Modelo para LEER LAS BASES (extracción). Gemma 4 E2B: ~26% más rápido que Granite y encontró más
    # datos en la comparación del S2. Granite (LLM_MODEL) sigue para el puntaje y las preguntas (RAG).
    # Vacío = usa LLM_MODEL.
    llm_model_extraccion: str = "gemma4:e2b"
    llm_think_extraccion: bool | None = None
    # Carpeta donde el navegador guarda las descargas (opción A de la carga de bases). Vacío = Descargas del usuario.
    carpeta_descargas: str = ""

    # Correo (HU-09: avisos antes del cierre y resumen diario). Con Gmail: verificación en 2 pasos activa y una
    # "contraseña de aplicación" (https://myaccount.google.com/apppasswords) en SMTP_CLAVE, nunca la clave normal.
    # Sin SMTP_USUARIO o SMTP_CLAVE no se envía nada (el panel avisa que falta configurarlo).
    smtp_servidor: str = "smtp.gmail.com"
    smtp_puerto: int = 587  # STARTTLS
    smtp_usuario: str = ""
    smtp_clave: str = ""
    correo_destino: str = ""  # quién recibe los avisos; vacío = el mismo SMTP_USUARIO
    # Días antes del cierre en que se avisa (una vez por cada uno). "3,1" = a 3 días y el último día.
    aviso_dias: str = "3,1"
    # Granite Guardian (segunda capa de guardrails, app/guardian.py). Vacío = solo las reglas de app/guardrails.py
    # (en el notebook, sin GPU, conviene dejarlo vacío). En CPU para no sacar a Granite de la GPU.
    guardian_modelo: str = "granite4.1-guardian:8b"
    guardian_en_cpu: bool = True
    # OCR para bases escaneadas (app/ocr.py): ollama pull glm-ocr. Vacío = se rechazan los PDF sin texto.
    ocr_modelo: str = "glm-ocr"
    # Dirección del panel, para los enlaces del correo
    panel_url: str = "http://127.0.0.1:8000"


settings = Settings()
