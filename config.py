"""
Carga y valida las variables de entorno del proyecto.
Define el sistema de categorias de status y helpers para clasificar.
Si falta alguna variable critica, falla inmediatamente con un error claro.
"""
import os
import re
import unicodedata
from dotenv import load_dotenv

# Carga las variables del archivo .env al entorno del sistema
load_dotenv()

# Variables de ClickUp
CLICKUP_TOKEN = os.getenv("CLICKUP_TOKEN")
CLICKUP_TEAM_ID = os.getenv("CLICKUP_TEAM_ID")

# Carpetas a monitorear (cliente -> folder_id).
# Es el folder "EQUIPO CREATIVOS" de cada space: ahi vive la produccion.
# SKIN+ salio del tracking: su space esta ARCHIVADO en ClickUp y su contenido
# se migro a Lyssoderma / Lyssoderma English.
# Proyecto Espana salio en nov-2026: su carpeta ya no existe en ClickUp (404).
FOLDER_SECRETS = {
    "HAIR BIOLABS":       "CLICKUP_FOLDER_ID_HAIRBIOLABS",
    "HAIR BIOLABS MX":    "CLICKUP_FOLDER_ID_HAIRBIOLABS_MX",
    "Lyssoderma":         "CLICKUP_FOLDER_ID_LYSSODERMA",
    "Lyssoderma English": "CLICKUP_FOLDER_ID_LYSSODERMA_EN",
    "ZENDI":              "CLICKUP_FOLDER_ID_ZENDI",
}
FOLDERS = {name: os.getenv(var) for name, var in FOLDER_SECRETS.items()}

# Listas que no entran a ninguna metrica. "Ideas creativas" es backlog de
# ideas, no trabajo de edicion: no debe contarle a ningun editor.
EXCLUDED_LISTS = ["ideas creativas"]

# Slack
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL")

# ---------------------------------------------------------------------------
# Meta Ads (reporte de rentabilidad por editor)
# ---------------------------------------------------------------------------
# Token con permiso ads_read (mejor de System User, no caduca) y las cuentas
# publicitarias separadas por coma ("act_123,act_456"). Solo en secrets/.env:
# el repo es publico.
META_ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN")
META_AD_ACCOUNTS = [a.strip() for a in os.getenv("META_AD_ACCOUNTS", "").split(",") if a.strip()]
META_API_VERSION = os.getenv("META_API_VERSION", "v24.0")

# Regla de Alberto (dic-2026): un editor no es rentable si el ROAS de sus
# anuncios esta por debajo de 1,2 o si sus conceptos no gastan.
ROAS_MIN_RENTABLE = 1.2
# Por debajo de esto (USD, gasto de todos sus conceptos del periodo) se
# considera que "no gasta": Meta no les da trafico. Mismo corte que David
# usa por concepto en su reporte de hit rate.
GASTO_MIN_USD = 150

# Nombre que aparece en Meta ("-Gonzalo-CSDavid") -> nombre en EDITOR_PAGOS /
# panel. Se compara normalizado (sin acentos ni mayusculas). Si un editor no
# esta aqui, se intenta por nombre de pila contra EDITOR_PAGOS.
META_EDITOR_ALIASES = {
    "alejandra":   "Alejandra Ramirez",
    "gonzalo":     "Gonzalo Flores",
    "gonzalo f.":  "Gonzalo Flores",
    "gonzalo f":   "Gonzalo Flores",
    "cristian":    "Cristian Echeverri",
    "dayana":      "Dayana Caicedo",
    "yesenia":     "Yesenia Casas Usuga",
    "daniel":      "Daniel Meneses",
    "ester":       "Ester Vosniuk",
    "leonidas":    "Leonidas",
    "olga":        "Olga Vasquez",
    "jimay":       "Jimay Montiel",
    "laura":       "Laura Becerra",
    "felipe":      "Felipe",
    "erick":       "Erick Morales",
}

# Regla de David: en la cuenta principal (HAIR_BIO_01) las imagenes que no
# dicen editor son de Alejandra. En hair 2 no (los estaticos son de Leonidas).
# Cuentas donde aplica: META_CUENTAS_IMAGENES (coma); por defecto la primera
# de META_AD_ACCOUNTS.
IMAGENES_SIN_EDITOR = "Alejandra Ramirez"
META_CUENTAS_IMAGENES = [a.strip() for a in os.getenv("META_CUENTAS_IMAGENES", "").split(",") if a.strip()] \
    or META_AD_ACCOUNTS[:1]

# Cobran pero su trabajo no son anuncios de Meta (CRO / landings): en el
# reporte salen como "no aplica" en vez de "no rentable".
META_NO_APLICA = {"Juan Daniel", "Milagros"}

# ---------------------------------------------------------------------------
# Sistema de categorias de status
# ---------------------------------------------------------------------------
# Cobertura de los 6 mapeos enviados:
# - HAIR BIOLABS / Diseno Grafico:   ASIGNADO, EN PROGRESO, COMPLETADO
# - HAIR BIOLABS / Produccion:       ASSIGNED, EN CURSO, REVISION, APROBADO, FINAL
# - SKIN+ / Produccion (SKIN):       ASSIGNED, EN CURSO, REVISION, APPROVED, FINAL
# - SKIN+ / Diseno Grafico:          ASIGNADO, EN CURSO, REVISION, APROBADO, FINALES
# - SKIN+ / Tareas:                  ASIGNADO, REVISAR, HECHO
STATUS_CATEGORIES = {
    "asignado":   ["asignado", "assigned"],
    "en_curso":   ["en progreso", "en curso", "in progress", "en proceso"],
    "revision":   ["revision", "revisar", "aprobacion"],
    # ZENDI (nov-2026): "lanzar" = aprobado y listo para subir a ads,
    # "lanzado-hecho" = ya lanzado (equivale a "testado").
    "aprobado":   ["aprobado", "approved", "lanzar"],
    # "testado" es el estado TERMINAL del flujo creativo: el material ya se
    # probo en ads. El flujo real es revision -> final -> testado, y tambien
    # aprobado -> testado. ClickUp le sella date_done, o sea que lo trata
    # como cierre. Es el 69% del tablero: dejarlo fuera subcontaba todo.
    "completado": ["completado", "final", "finales", "hecho", "complete", "testado",
                   "lanzado-hecho"],
}

# Status que ignoramos completamente (no entran en ninguna metrica).
# - draft: estado de trabajo intermedio, no cierre (assigned -> draft -> testado)
# - en tierra / ejecutando / backlog / hold: estados de ideas y pausas
IGNORED_STATUSES = [
    "to do", "draft", "borrador", "pendiente", "archivado", "leer",
    "en tierra", "ejecutando", "backlog", "hold",
]

# Orden en que aparecen las categorias en el reporte
CATEGORY_ORDER = ["asignado", "en_curso", "revision", "aprobado", "completado"]

# Labels visibles en el reporte de Slack
CATEGORY_LABELS = {
    "asignado":   "Asignados",
    "en_curso":   "En curso hoy",
    "revision":   "En revision hoy",
    "aprobado":   "Aprobados hoy",
    "completado": "Completados hoy",
}

# Emojis por categoria (formato Slack :name:)
CATEGORY_EMOJIS = {
    "asignado":   ":pushpin:",
    "en_curso":   ":arrows_counterclockwise:",
    "revision":   ":eyes:",
    "aprobado":   ":white_check_mark:",
    "completado": ":checkered_flag:",
}

# Semaforo de productividad semanal (completados + aprobados)
SEMAFORO_THRESHOLDS = {"green": 9, "yellow": 4, "red": 1}
SEMAFORO_EMOJIS = {
    "green":  ":large_green_circle:",
    "yellow": ":large_yellow_circle:",
    "red":    ":red_circle:",
    "none":   ":white_circle:",
}


def get_semaforo(count):
    if count >= SEMAFORO_THRESHOLDS["green"]:
        return SEMAFORO_EMOJIS["green"]
    elif count >= SEMAFORO_THRESHOLDS["yellow"]:
        return SEMAFORO_EMOJIS["yellow"]
    elif count >= SEMAFORO_THRESHOLDS["red"]:
        return SEMAFORO_EMOJIS["red"]
    return SEMAFORO_EMOJIS["none"]


# Compatibilidad hacia atras: scripts viejos siguen importando esto.
COMPLETED_STATUSES = set(STATUS_CATEGORIES["completado"])


def _normalize(text):
    """Normaliza texto para matching: lowercase, sin acentos, sin espacios extra."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFD", text)
    no_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
    # Colapsa espacios internos para tolerar "en  curso" o "Ideas  creativas"
    return re.sub(r"\s+", " ", no_accents).strip().lower()


def normalize_editor(name):
    """
    Normaliza el nombre de un editor para que variantes de capitalizacion
    cuenten como la misma persona en agregaciones.

    Casos reales detectados en data:
      - "MIchel Isla Gordillo"   <-> "Michel Isla Gordillo"
      - "  Alejandra  Ramirez "  <-> "Alejandra Ramirez"

    Estrategia:
      1. Strip de espacios.
      2. Colapsar espacios multiples a uno solo.
      3. Title case por palabra (respetando acentos).
      4. Conserva el nombre de display (no lowercase) para que se vea bien.

    Devuelve string vacio si entra vacio o None.
    """
    if not name:
        return ""

    cleaned = re.sub(r"\s+", " ", name).strip()
    if not cleaned:
        return ""

    # Title case sensible a unicode (str.title() rompe con apostrofes y acentos
    # en algunos casos, pero para nombres latinos basicos funciona bien).
    return " ".join(word.capitalize() for word in cleaned.split(" "))


def categorize_status(status_name):
    """
    Devuelve la categoria a la que pertenece un status, o None si esta
    en ignorados o no matchea ninguna categoria conocida.
    Case-insensitive y tolerante a acentos.

    Ejemplos:
        categorize_status("REVISION")  -> "revision"
        categorize_status("APROBADO")  -> "aprobado"
        categorize_status("Approved")  -> "aprobado"
        categorize_status("DRAFT")     -> None (ignorado)
        categorize_status("xyz")       -> None (no matchea)
    """
    if not status_name:
        return None

    normalized = _normalize(status_name)

    if normalized in IGNORED_STATUSES:
        return None

    for category, status_list in STATUS_CATEGORIES.items():
        if normalized in [_normalize(s) for s in status_list]:
            return category

    return None


def is_excluded_list(list_name):
    """
    True si la lista no debe entrar en ninguna metrica (ej: "Ideas creativas").
    Tolerante a acentos, mayusculas y espacios.
    """
    normalized = _normalize(list_name)
    return any(normalized == _normalize(x) for x in EXCLUDED_LISTS)


def is_completed_status(status):
    """
    Mantiene compatibilidad: True si el status cuenta como 'completado'.
    Ahora se basa en el sistema de categorias.
    """
    return categorize_status(status) == "completado"


def get_active_folders():
    """
    Devuelve (activas, faltantes): solo los proyectos que tienen folder_id.

    Un proyecto sin su secret configurado NO debe tumbar todo el sistema:
    se saltea y se avisa. Antes, una sola variable faltante hacia fallar la
    recoleccion entera y dejaba todos los reportes sin datos.
    """
    activas = {k: v for k, v in FOLDERS.items() if v}
    faltantes = [k for k, v in FOLDERS.items() if not v]
    return activas, faltantes


def validate_config():
    """
    Verifica lo verdaderamente critico. Devuelve la lista de proyectos sin
    configurar para que quien llame pueda avisar sin abortar.

    Solo falla si falta algo sin lo cual el sistema no puede operar:
    token, team, webhook, o CERO proyectos configurados.
    """
    missing = []
    if not CLICKUP_TOKEN:
        missing.append("CLICKUP_TOKEN")
    if not CLICKUP_TEAM_ID:
        missing.append("CLICKUP_TEAM_ID")
    if not SLACK_WEBHOOK_URL:
        missing.append("SLACK_WEBHOOK_URL")

    activas, faltantes = get_active_folders()
    if not activas:
        missing.append(
            "al menos un CLICKUP_FOLDER_ID (no hay ningun proyecto configurado)"
        )

    if missing:
        raise EnvironmentError(
            f"Faltan las siguientes variables en .env: {', '.join(missing)}"
        )

    print("Configuracion cargada correctamente")
    print(f"  - Team ID: {CLICKUP_TEAM_ID}")
    print(f"  - Proyectos activos: {len(activas)}")
    for name in activas:
        print(f"    - {name}")
    if faltantes:
        print(f"  - SIN CONFIGURAR ({len(faltantes)}): {', '.join(faltantes)}")
        print("    Agrega su CLICKUP_FOLDER_ID en los secrets para incluirlos.")
    print(f"  - Categorias de status: {list(STATUS_CATEGORIES.keys())}")

    return faltantes


if __name__ == "__main__":
    validate_config()

    # Smoke tests del categorizador
    print("\nSmoke tests categorize_status:")
    test_cases = [
        ("ASIGNADO",     "asignado"),
        ("Assigned",     "asignado"),
        ("EN PROGRESO",  "en_curso"),
        ("EN CURSO",     "en_curso"),
        ("REVISION",     "revision"),
        ("REVISAR",      "revision"),
        ("APROBADO",     "aprobado"),
        ("APPROVED",     "aprobado"),
        ("COMPLETADO",   "completado"),
        ("FINAL",        "completado"),
        ("FINALES",      "completado"),
        ("HECHO",        "completado"),
        ("complete",     "completado"),
        ("DRAFT",        None),
        ("BORRADOR",     None),
        ("TO DO",        None),
        ("PENDIENTE",    None),
        ("ARCHIVADO",    None),
        ("TESTADO",      None),
        ("xyz random",   None),
        ("",             None),
        (None,           None),
    ]
    failures = 0
    for status, expected in test_cases:
        got = categorize_status(status)
        ok = "OK " if got == expected else "FAIL"
        if got != expected:
            failures += 1
        print(f"  {ok}  categorize_status({status!r:20}) -> {got!r:14} (esperado {expected!r})")
    print(f"\n{len(test_cases) - failures}/{len(test_cases)} pasaron")

    # Smoke tests de normalize_editor
    print("\nSmoke tests normalize_editor:")
    name_cases = [
        ("MIchel Isla Gordillo",   "Michel Isla Gordillo"),
        ("michel isla gordillo",   "Michel Isla Gordillo"),
        ("  Alejandra  Ramirez ",  "Alejandra Ramirez"),
        ("ALEJANDRA RAMIREZ",      "Alejandra Ramirez"),
        ("Gonzalo Millán",         "Gonzalo Millán"),
        ("",                       ""),
        (None,                     ""),
    ]
    for inp, expected in name_cases:
        got = normalize_editor(inp)
        ok = "OK " if got == expected else "FAIL"
        print(f"  {ok}  normalize_editor({inp!r:30}) -> {got!r}")
