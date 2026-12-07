# clickup-slack-reporter
Reporte automático de productividad de editores desde ClickUp a Slack

## Rentabilidad por editor (Meta)

`rentabilidad_report.py` cruza lo que cuesta cada editor (secret `EDITOR_PAGOS`) con el gasto y el ROAS
de sus anuncios en Meta, y manda a Slack quién no es rentable.

- **Regla (Alberto):** no rentable = ROAS < 1,2, o sus conceptos no gastan (menos de 150 $ en total).
  Los umbrales están en `config.py` (`ROAS_MIN_RENTABLE`, `GASTO_MIN_USD`).
- **Cuándo:** cada 2 semanas (lunes de semana ISO par, anuncios de las últimas 4 semanas) y el día 2 de
  cada mes (anuncios lanzados el mes anterior, como el reporte de hit rate de David).
- **Editor:** sale del nombre del anuncio o de su conjunto: `...-Editor-CSNombre`. Si aparece un nombre
  nuevo, el reporte lo lista como "no reconocido": añadirlo a `META_EDITOR_ALIASES` en `config.py`.
- **Secrets:** `META_ACCESS_TOKEN` (token de System User de Business Manager con permiso `ads_read`;
  si caduca, el reporte avisa en Slack) y `META_AD_ACCOUNTS` (IDs `act_...` separados por coma).
- **Probar en local:** poner los secrets en `.env` y correr
  `python rentabilidad_report.py --mes 2026-11 --vista-previa` (no envía nada).
