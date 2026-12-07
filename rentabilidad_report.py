"""
Reporte de rentabilidad por editor: cruza lo que cuesta cada editor con lo
que gastan y venden sus anuncios en Meta, y dice quien no es rentable.

Regla (Alberto, dic-2026): un editor NO es rentable si
  - el ROAS de sus anuncios del periodo esta por debajo de 1,2, o
  - sus conceptos no gastan (Meta no les da trafico).

Cuando se manda (a #reporting-operations, via SLACK_WEBHOOK_URL):
  - Quincenal: lunes de semana ISO par. Anuncios lanzados en las ultimas 4
    semanas, gasto y ROAS acumulados hasta ayer.
  - Mensual: dia 2. Anuncios lanzados el mes anterior, acumulado hasta fin de
    mes (misma metodologia que el reporte de hit rate de David).

Datos:
  - Coste: secret EDITOR_PAGOS (mismo que cost_report.py).
  - Meta: secrets META_ACCESS_TOKEN y META_AD_ACCOUNTS. Ver meta_client.py.

IMPORTANTE: los logs de GitHub Actions son publicos. Este script no imprime
montos salvo en --vista-previa.

Uso:
    python rentabilidad_report.py --quincenal              # solo envia en semana par
    python rentabilidad_report.py --quincenal --forzar     # envia igual
    python rentabilidad_report.py --mes 2026-11
    python rentabilidad_report.py --mes 2026-11 --vista-previa
"""
import argparse
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from config import (GASTO_MIN_USD, IMAGENES_SIN_EDITOR, META_CUENTAS_IMAGENES, META_EDITOR_ALIASES,
                    META_NO_APLICA, ROAS_MIN_RENTABLE, normalize_editor)
from clickup_client import get_tasks_from_list
from cost_report import PagosError, SIMBOLOS_MONEDA, load_pagos
from meta_client import MetaError, anuncios_lanzados, clasificar, formatos, resolver_editor
from monthly_panel import FUENTES, RE_CONCEPTO
from slack_client import send_alert, send_to_slack

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _num(x, dec=0):
    """Formato espanol: 25.189 / 1,52."""
    s = f"{x:,.{dec}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def periodo_quincenal(hoy):
    """Lanzados en las 4 semanas que terminan ayer; acumulado hasta ayer."""
    corte = hoy - timedelta(days=1)
    return corte - timedelta(days=27), corte, corte


def periodo_mensual(mes):
    inicio = datetime.strptime(mes, "%Y-%m").date()
    fin = (inicio.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return inicio, fin, fin


def editores_por_concepto(editores_conocidos, marcas=("HAIR ES", "HAIR USA-MEX")):
    """
    {"L70-C417": editor} desde las tareas de ClickUp (Produccion y Diseno de
    HAIR). Sirve para los anuncios cuyo nombre no dice el editor, como hace
    David con su hoja de planificacion. Si una tarea tiene varios asignados
    reconocidos, el concepto queda sin editor (no se adivina).
    """
    mapa = defaultdict(set)
    for marca, _, rol, list_id in FUENTES:
        if marca not in marcas or rol == "cro":
            continue
        for t in get_tasks_from_list(list_id, include_closed=True):
            m = RE_CONCEPTO.search(t.get("name", ""))
            if not m:
                continue
            for a in t.get("assignees", []):
                nombre = normalize_editor(a.get("username"))
                editor = nombre if normalize_editor(nombre) in {normalize_editor(e) for e in editores_conocidos}                     else resolver_editor(nombre.split(" ")[0], editores_conocidos)
                if editor:
                    mapa[f"L{int(m.group(1))}-C{int(m.group(2))}"].add(editor)
    return {c: next(iter(eds)) for c, eds in mapa.items() if len(eds) == 1}


def completar_editores(anuncios, editores_conocidos):
    """
    Para los anuncios sin editor en el nombre, en este orden:
      1. El asignado de la tarea de ClickUp con el mismo codigo de concepto.
      2. Si es una imagen de la cuenta principal: Alejandra (regla de David).
    Devuelve cuantos se completaron por cada via.
    """
    hechos = {"clickup": 0, "imagen": 0}
    sin = [a for a in anuncios if not a["editor"]]
    if not sin:
        return hechos
    try:
        mapa = editores_por_concepto(editores_conocidos)
    except Exception as e:
        print(f"Warning: no se pudo leer ClickUp para completar editores: {e}")
        mapa = {}
    for a in sin:
        editor = mapa.get(a["concepto"])
        if editor:
            a.update(editor=editor, sin_reconocer=None)
            hechos["clickup"] += 1

    cuentas = {c if c.startswith("act_") else f"act_{c}" for c in META_CUENTAS_IMAGENES}
    candidatos = [a for a in anuncios if not a["editor"]
                  and (a["cuenta"] if a["cuenta"].startswith("act_") else f"act_{a['cuenta']}") in cuentas]
    if candidatos:
        tipo = formatos(a["ad_id"] for a in candidatos)
        for a in candidatos:
            if tipo.get(a["ad_id"]) == "imagen":
                a.update(editor=IMAGENES_SIN_EDITOR, sin_reconocer=None)
                hechos["imagen"] += 1
    return hechos


def resumir(anuncios, pagos):
    """
    Agrupa los anuncios por editor y aplica la regla. Devuelve
    (filas, sin_editor) donde sin_editor = (n_anuncios, gasto, {candidato: n}).
    """
    por_editor = defaultdict(lambda: {"gasto": 0.0, "ventas": 0.0, "anuncios": 0,
                                      "conceptos": defaultdict(float)})
    sin = {"anuncios": 0, "gasto": 0.0, "candidatos": defaultdict(int)}
    for a in anuncios:
        if not a["editor"]:
            sin["anuncios"] += 1
            sin["gasto"] += a["gasto"]
            if a["sin_reconocer"]:
                sin["candidatos"][a["sin_reconocer"]] += 1
            continue
        e = por_editor[normalize_editor(a["editor"])]
        e["nombre"] = a["editor"]
        e["gasto"] += a["gasto"]
        e["ventas"] += a["ventas"]
        e["anuncios"] += 1
        e["conceptos"][a["concepto"]] += a["gasto"]

    filas = []
    claves = set(por_editor) | set(pagos)
    for clave in claves:
        d = por_editor.get(clave)
        p = pagos.get(clave)
        nombre = (p or {}).get("nombre") or d["nombre"]
        fila = {"editor": nombre, "coste_semanal": p["coste"] if p else None, "con_pago": bool(p)}
        if not d:
            fila.update(gasto=0.0, ventas=0.0, roas=None, conceptos=0, sin_gasto=0, anuncios=0,
                        estado="no aplica" if nombre in META_NO_APLICA else "sin anuncios")
        else:
            roas = d["ventas"] / d["gasto"] if d["gasto"] else 0.0
            sin_gasto = sum(1 for g in d["conceptos"].values() if g < GASTO_MIN_USD)
            if not p and pagos:
                # Sin coste cargado (p. ej. ya no esta en el equipo): no se
                # juzga, solo sale en una nota.
                estado, motivo = "sin coste", None
            elif d["gasto"] < GASTO_MIN_USD:
                estado, motivo = "no rentable", "sus conceptos no gastan"
            elif roas < ROAS_MIN_RENTABLE:
                estado, motivo = "no rentable", f"ROAS {_num(roas, 2)}"
            else:
                estado, motivo = "rentable", None
            fila.update(gasto=d["gasto"], ventas=d["ventas"], roas=roas, anuncios=d["anuncios"],
                        conceptos=len(d["conceptos"]), sin_gasto=sin_gasto,
                        estado=estado, motivo=motivo)
        filas.append(fila)

    orden = {"no rentable": 0, "rentable": 1, "sin anuncios": 2, "no aplica": 3, "sin coste": 4}
    filas.sort(key=lambda f: (orden[f["estado"]], f["roas"] if f["roas"] is not None else 0, f["editor"]))
    return filas, sin


def build_blocks(filas, sin, moneda, titulo, desde, hasta, corte, semanas):
    simbolo = SIMBOLOS_MONEDA.get((moneda or "").upper(), "$")
    rojos = [f for f in filas if f["estado"] == "no rentable"]
    sin_anuncios = [f for f in filas if f["estado"] == "sin anuncios"]

    if rojos:
        alerta = "\n".join(
            f":red_circle: *{f['editor']}*: {f['motivo']} "
            f"({_num(f['gasto'])} $ de gasto en {f['conceptos']} concepto{'s' if f['conceptos'] != 1 else ''})"
            for f in rojos
        )
    else:
        alerta = ":large_green_circle: Todos los editores con anuncios están por encima de ROAS " \
                 f"{_num(ROAS_MIN_RENTABLE, 1)}."

    w = max([len("Editor")] + [len(f["editor"]) for f in filas])
    lineas = [f"{'Editor':<{w}}  {'Coste':>8}  {'Gasto':>8}  ROAS  Conc.  No gastan  Rentable"]
    for f in filas:
        if f["estado"] in ("sin anuncios", "no aplica", "sin coste"):
            continue
        coste = f"{simbolo}{_num(f['coste_semanal'] * semanas)}" if f["coste_semanal"] is not None else "—"
        icono = "NO" if f["estado"] == "no rentable" else "si"
        lineas.append(
            f"{f['editor']:<{w}}  {coste:>8}  {_num(f['gasto']) + ' $':>8}  "
            f"{_num(f['roas'], 2):>4}  {f['conceptos']:>5}  {f['sin_gasto']:>9}  {icono}"
        )

    periodo = f"anuncios lanzados del {desde.day} {MESES[desde.month - 1][:3]} al " \
              f"{hasta.day} {MESES[hasta.month - 1][:3]}, datos de Meta hasta el {corte.day} " \
              f"{MESES[corte.month - 1][:3]}"
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "emoji": True, "text": titulo}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": periodo}]},
        {"type": "section", "text": {"type": "mrkdwn", "text": alerta}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "```" + "\n".join(lineas) + "```"}},
    ]

    notas = []
    if sin_anuncios:
        notas.append(":grey_question: *Cobran pero no tienen anuncios en Meta en este periodo:* "
                     + ", ".join(f["editor"] for f in sin_anuncios))
    sin_pago = [f for f in filas if f["estado"] == "sin coste"]
    if sin_pago:
        notas.append(":information_source: *Con anuncios pero sin coste cargado (no se evalúan):* "
                     + ", ".join(f"{f['editor']} ({_num(f['gasto'])} $, ROAS {_num(f['roas'], 2)})" for f in sin_pago))
    if sin["anuncios"]:
        nota = (f":mag: {sin['anuncios']} anuncios ({_num(sin['gasto'])} $) no dicen quién los editó "
                "(creadores, externos o sin -Editor- en el nombre ni en ClickUp); no entran en el cálculo.")
        notas.append(nota)
    if notas:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(notas)}})

    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
        f"_No rentable = ROAS < {_num(ROAS_MIN_RENTABLE, 1)} o menos de {GASTO_MIN_USD} $ de gasto "
        f"entre todos sus conceptos. Coste = sueldo del periodo ({simbolo}); gasto y ventas de Meta en $. "
        f"\"No gastan\" = conceptos con menos de {GASTO_MIN_USD} $. Los anuncios con menos de 2 "
        "semanas todavía no tienen un ROAS fiable._"}]})
    return blocks


def _print_preview(blocks):
    for b in blocks:
        if b["type"] == "header":
            print(b["text"]["text"])
        elif b["type"] == "section":
            print(b["text"]["text"].replace("```", ""))
        elif b["type"] == "context":
            print(b["elements"][0]["text"])
        print()


def main():
    parser = argparse.ArgumentParser(description="Reporte de rentabilidad por editor (Meta + coste)")
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument("--quincenal", action="store_true", help="Ultimas 4 semanas. Solo envia en semana ISO par.")
    modo.add_argument("--mes", help="Mes AAAA-MM, o 'anterior' para el mes pasado.")
    parser.add_argument("--forzar", action="store_true", help="Con --quincenal: envia aunque sea semana impar.")
    parser.add_argument("--vista-previa", action="store_true", help="Muestra el mensaje y NO lo envia a Slack.")
    args = parser.parse_args()

    hoy = datetime.now(timezone.utc).date()
    if args.quincenal:
        semana = hoy.isocalendar()[1]
        if semana % 2 and not (args.forzar or args.vista_previa):
            print(f"Semana ISO {semana} impar: el reporte quincenal toca la semana que viene.")
            return
        desde, hasta, corte = periodo_quincenal(hoy)
        titulo = ":money_with_wings: Rentabilidad por editor · quincenal"
    else:
        mes = args.mes
        if mes == "anterior":
            mes = (hoy.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        try:
            desde, hasta, corte = periodo_mensual(mes)
        except ValueError:
            raise SystemExit(f"--mes debe ser AAAA-MM o 'anterior' (llego {args.mes!r})")
        titulo = f":money_with_wings: Rentabilidad por editor · {MESES[desde.month - 1]} {desde.year}"
    semanas = ((hasta - desde).days + 1) / 7
    print(f"Periodo: lanzados {desde} a {hasta}, datos hasta {corte}")

    try:
        if os.getenv("EDITOR_PAGOS", "").strip():
            moneda, pagos = load_pagos()
        else:
            # Sin sueldos el veredicto (ROAS y gasto) sigue valiendo: se
            # evalua a todos y la columna de coste sale vacia.
            moneda, pagos = None, {}
            print("Aviso: EDITOR_PAGOS vacio; el reporte sale sin costes.")
        print(f"Editores con pago cargado: {len(pagos)}")
        anuncios = anuncios_lanzados(desde, hasta, corte)
    except (PagosError, MetaError) as e:
        print(f"ERROR: {e}")
        if not args.vista_previa:
            send_alert("Reporte de rentabilidad (Meta) no se pudo generar", str(e))
        sys.exit(1)

    nombres = [p["nombre"] for p in pagos.values()] or sorted(set(META_EDITOR_ALIASES.values()))
    for a in anuncios:
        clasificar(a, nombres)
    try:
        hechos = completar_editores(anuncios, nombres)
    except MetaError as e:
        print(f"ERROR: {e}")
        if not args.vista_previa:
            send_alert("Reporte de rentabilidad (Meta) no se pudo generar", str(e))
        sys.exit(1)
    print(f"Editor completado por ClickUp: {hechos['clickup']} · imagenes a {IMAGENES_SIN_EDITOR}: {hechos['imagen']}")
    filas, sin = resumir(anuncios, pagos)

    # Solo conteos en el log (los logs de Actions son publicos).
    print(f"Anuncios: {len(anuncios)} · sin editor: {sin['anuncios']}")
    print("Estado por editor: " + ", ".join(f"{f['editor']}={f['estado']}" for f in filas))
    if sin["candidatos"]:
        print(f"Nombres no reconocidos (anadir a META_EDITOR_ALIASES): {dict(sin['candidatos'])}")

    blocks = build_blocks(filas, sin, moneda, titulo, desde, hasta, corte, semanas)
    if not pagos:
        blocks.insert(-1, {"type": "section", "text": {"type": "mrkdwn", "text":
            ":warning: *Sin sueldos cargados:* la columna de coste sale vacía. "
            "El veredicto (ROAS y gasto) no depende del coste."}})
    if args.vista_previa:
        print("\n" + "=" * 60 + "\nVISTA PREVIA (no se envio a Slack)\n" + "=" * 60 + "\n")
        _print_preview(blocks)
        return
    send_to_slack(blocks, fallback_text="Rentabilidad por editor")


if __name__ == "__main__":
    main()
