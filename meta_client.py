"""
Cliente de Meta Ads (Graph API, solo lectura) para el reporte de rentabilidad.

Que hace:
1. Baja el gasto y las ventas por anuncio de las cuentas de META_AD_ACCOUNTS.
2. Saca del nombre del anuncio (o de su conjunto) quien lo edito y quien lo
   pidio. Nomenclatura (David, dic-2026): "...-Editor-CSNombre", p. ej.
   "BOF-L70-C417 Warehouse-Gonzalo-CSDavid-V1".
3. Agrupa los anuncios por concepto (codigo L70-C417, o "Concepto propio #N").

Metodologia (igual que el reporte "Hit rate editores y CS" de David):
- Fecha de lanzamiento = primer dia con gasto.
- Gasto y ROAS acumulados desde el lanzamiento hasta la fecha de corte.
- Solo entran los anuncios lanzados en el periodo; los viejos no, aunque
  sigan gastando.

Documentacion: https://developers.facebook.com/docs/marketing-api/insights
"""
import re
import time
from datetime import date, timedelta

import requests

from config import (
    META_ACCESS_TOKEN,
    META_AD_ACCOUNTS,
    META_API_VERSION,
    META_EDITOR_ALIASES,
    _normalize,
)

BASE_URL = f"https://graph.facebook.com/{META_API_VERSION}"
MAX_RETRIES = 4
RETRY_STATUSES = {429, 500, 502, 503, 504}
# Codigos de Meta de "demasiadas llamadas": se reintentan igual que un 429.
RATE_LIMIT_CODES = {4, 17, 32, 613, 80000, 80004}

# Ventas: se toma el primer tipo que exista (no se suman: se solapan).
PURCHASE_TYPES = ("omni_purchase", "offsite_conversion.fb_pixel_purchase", "purchase")

# Cuantos dias antes del periodo se mira para saber si un anuncio ya gastaba
# (y por tanto no es nuevo). Un relanzamiento con el mismo anuncio no cuenta.
DIAS_HISTORIA = 120


class MetaError(Exception):
    """Falta configuracion o Meta rechazo la llamada (token, permisos...)."""


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def _get(url, params):
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            r = requests.get(url, params=params, timeout=60)
        except requests.RequestException as e:
            last_error = f"error de red: {e}"
        else:
            if r.status_code == 200:
                return r.json()
            try:
                err = r.json().get("error", {})
            except ValueError:
                err = {}
            code = err.get("code")
            if code == 190 or r.status_code == 401:
                raise MetaError(
                    "El token de Meta es invalido o caduco. Pide uno nuevo (System User "
                    "con permiso ads_read) y actualiza el secret META_ACCESS_TOKEN."
                )
            limite = code in RATE_LIMIT_CODES or r.status_code == 429
            if not limite and (code in (10, 200, 294) or r.status_code == 403):
                raise MetaError(
                    f"El token de Meta no tiene permiso para leer esta cuenta: "
                    f"{err.get('message', r.text[:150])}"
                )
            if r.status_code not in RETRY_STATUSES and not limite:
                raise MetaError(f"Error {r.status_code} de Meta: {err.get('message', r.text[:200])}")
            last_error = f"HTTP {r.status_code}: {err.get('message', r.text[:120])}"
            if limite:
                last_error = "limite de llamadas de Meta: " + last_error

        if attempt < MAX_RETRIES - 1:
            # El limite de Meta se libera en minutos, no en segundos.
            wait = (60 if last_error and last_error.startswith("limite") else 5) * 2 ** attempt
            print(f"   Reintento {attempt + 1}/{MAX_RETRIES - 1} en {wait}s ({last_error})")
            time.sleep(wait)
    raise MetaError(f"Meta fallo tras {MAX_RETRIES} intentos: {last_error}")


def _insights(account_id, desde, hasta, diario):
    """Filas de insights a nivel anuncio entre desde y hasta (date, inclusive)."""
    if not account_id.startswith("act_"):
        account_id = f"act_{account_id}"
    params = {
        "access_token": META_ACCESS_TOKEN,
        "level": "ad",
        "fields": "ad_id,ad_name,adset_name,campaign_name,spend,action_values",
        "time_range": f'{{"since":"{desde.isoformat()}","until":"{hasta.isoformat()}"}}',
        "limit": 500,
    }
    if diario:
        params["time_increment"] = 1
    url, filas = f"{BASE_URL}/{account_id}/insights", []
    while url:
        data = _get(url, params)
        filas.extend(data.get("data", []))
        url = data.get("paging", {}).get("next")
        params = None  # "next" ya trae todos los parametros
    return filas


def _ventas(fila):
    valores = {a.get("action_type"): a.get("value") for a in fila.get("action_values") or []}
    for t in PURCHASE_TYPES:
        if t in valores:
            return float(valores[t])
    return 0.0


def anuncios_lanzados(desde, hasta, corte):
    """
    Anuncios lanzados (primer gasto) entre `desde` y `hasta`, con gasto y
    ventas acumulados hasta `corte` (dates, inclusive).

    Devuelve una lista de dicts: cuenta, ad_id, ad_name, adset_name, lanzado,
    gasto, ventas.
    """
    if not META_ACCESS_TOKEN:
        raise MetaError("Falta el secret META_ACCESS_TOKEN (token de Meta con permiso ads_read).")
    if not META_AD_ACCOUNTS:
        raise MetaError('Falta el secret META_AD_ACCOUNTS (IDs de cuentas separados por coma, "act_...").')

    anuncios = []
    for cuenta in META_AD_ACCOUNTS:
        # Anuncios que ya gastaban antes del periodo: no son lanzamientos nuevos.
        previos = {
            f["ad_id"] for f in _insights(cuenta, desde - timedelta(days=DIAS_HISTORIA),
                                          desde - timedelta(days=1), diario=False)
            if float(f.get("spend") or 0) > 0
        }
        por_ad = {}
        # Si el corte coincide con el fin del periodo (los dos modos del
        # reporte), basta el total por anuncio: 1 fila por anuncio en vez de
        # 1 por dia, muchas menos llamadas al limite de Meta.
        diario = corte > hasta
        for f in _insights(cuenta, desde, corte, diario=diario):
            gasto = float(f.get("spend") or 0)
            if f["ad_id"] in previos or gasto <= 0 and f["ad_id"] not in por_ad:
                continue
            dia = date.fromisoformat(f["date_start"])
            a = por_ad.setdefault(f["ad_id"], {
                "cuenta": cuenta, "ad_id": f["ad_id"], "ad_name": f.get("ad_name", ""),
                "adset_name": f.get("adset_name", ""), "lanzado": dia, "gasto": 0.0, "ventas": 0.0,
            })
            a["lanzado"] = min(a["lanzado"], dia)
            a["gasto"] += gasto
            a["ventas"] += _ventas(f)
        nuevos = [a for a in por_ad.values() if a["lanzado"] <= hasta]
        print(f"  {cuenta}: {len(nuevos)} anuncios lanzados en el periodo")
        anuncios.extend(nuevos)
    return anuncios


def formatos(ad_ids):
    """{ad_id: "video" | "imagen"} segun el creative de cada anuncio."""
    resultado, ids = {}, list(ad_ids)
    for i in range(0, len(ids), 50):
        data = _get(BASE_URL + "/", {
            "access_token": META_ACCESS_TOKEN,
            "ids": ",".join(ids[i:i + 50]),
            "fields": "creative{object_type,video_id,asset_feed_spec}",
        })
        for ad_id, ad in data.items():
            c = ad.get("creative") or {}
            es_video = (c.get("video_id") or c.get("object_type") == "VIDEO"
                        or (c.get("asset_feed_spec") or {}).get("videos"))
            resultado[ad_id] = "video" if es_video else "imagen"
    return resultado


# ---------------------------------------------------------------------------
# Nombres: editor, CS y concepto
# ---------------------------------------------------------------------------

# "-CSDavid", "- CSalberto", " CS Alejandra", "-CsGonzalo". Tiene que venir
# despues de un guion o espacio para no confundir palabras que empiezan por cs.
RE_CS = re.compile(r"(?:^|[-\s])CS\s*([A-Za-zÁÉÍÓÚáéíóúÑñ]+(?:\s+[A-Z]\.)?)", re.I)
RE_CONCEPTO = re.compile(r"\bL(\d+)\s*-\s*C?(\d+)\b", re.I)
RE_PROPIO = re.compile(r"concepto\s+propio\s*-?\s*#\s*(\d+)", re.I)


def resolver_editor(nombre_meta, editores_conocidos=()):
    """
    Nombre corto de Meta ("Gonzalo", "GONZALO", "Gonzalo F.") -> nombre
    completo, o None si no se reconoce. Primero el mapa de alias de
    config.py; si no esta, un unico editor de `editores_conocidos` (los de
    EDITOR_PAGOS) cuyo nombre de pila coincida.
    """
    clave = _normalize(nombre_meta)
    if not clave:
        return None
    if clave in META_EDITOR_ALIASES:
        return META_EDITOR_ALIASES[clave]
    candidatos = [e for e in editores_conocidos if _normalize(e).split(" ")[0] == clave]
    return candidatos[0] if len(candidatos) == 1 else None


def _parse_nombre(nombre, editores_conocidos):
    """(editor, cs, candidato_sin_reconocer) de un nombre de anuncio o conjunto."""
    m = RE_CS.search(nombre or "")
    if not m:
        return None, None, None
    cs = m.group(1).strip()
    antes = nombre[:m.start(1)]
    antes = re.sub(r"CS\s*$", "", antes, flags=re.I)
    trozos = [t.strip() for t in antes.split("-") if t.strip()]
    candidato = trozos[-1] if trozos else ""
    editor = resolver_editor(candidato, editores_conocidos)
    if not editor and candidato:
        # "Padre-Dayana CS Alejandra": el editor es la ultima palabra.
        editor = resolver_editor(candidato.split()[-1], editores_conocidos)
    if not editor and RE_PROPIO.search(nombre):
        # "Concepto propio - #1 ... -CsGonzalo": lo hizo y lo pidio el mismo.
        editor = resolver_editor(cs, editores_conocidos)
        candidato = None
    return editor, cs, (None if editor else candidato)


def clasificar(anuncio, editores_conocidos=()):
    """
    Anade al anuncio: editor, cs, concepto y sin_reconocer (el trozo del
    nombre que parecia un editor pero no esta en el mapa, para corregirlo).
    """
    editor = cs = pendiente = None
    for campo in ("ad_name", "adset_name"):
        e, c, p = _parse_nombre(anuncio.get(campo, ""), editores_conocidos)
        cs = cs or c
        pendiente = pendiente or p
        if e:
            editor = e
            break

    texto = f"{anuncio.get('ad_name', '')} {anuncio.get('adset_name', '')}"
    m = RE_CONCEPTO.search(texto)
    if m:
        concepto = f"L{int(m.group(1))}-C{int(m.group(2))}"
    elif RE_PROPIO.search(texto):
        concepto = f"Propio #{RE_PROPIO.search(texto).group(1)} ({cs or editor or '?'})"
    else:
        concepto = anuncio.get("adset_name") or anuncio.get("ad_name", "")

    anuncio.update(editor=editor, cs=cs, concepto=concepto,
                   sin_reconocer=None if editor else pendiente)
    return anuncio
