"""Intervalos inclusivos para os filtros e a comparação do painel."""

from calendar import monthrange
from datetime import date, timedelta


PRESETS = (
    "Este mês", "Mês anterior", "Esta quinzena", "Quinzena anterior",
    "Últimos 15 dias", "Últimos 30 dias", "Este ano", "Todo o período", "Personalizado",
)
DAY = timedelta(days=1)


def _period_start(day, fortnight):
    return day.replace(day=16 if fortnight and day.day >= 16 else 1)


def period_bounds(preset, today, selection=None):
    """Retorna o período selecionado e a base anterior de comparação."""
    if preset == "Todo o período":
        return None, None

    if preset == "Este ano":
        previous_year = today.year - 1
        last_day = monthrange(previous_year, today.month)[1]
        previous_end = date(previous_year, today.month, min(today.day, last_day))
        return (date(today.year, 1, 1), today), (date(previous_year, 1, 1), previous_end)

    if preset in ("Este mês", "Mês anterior", "Esta quinzena", "Quinzena anterior"):
        fortnight = preset in ("Esta quinzena", "Quinzena anterior")
        closed = preset in ("Mês anterior", "Quinzena anterior")
        end = _period_start(today, fortnight) - DAY if closed else today
        start = _period_start(end, fortnight)
        previous_end = start - DAY
        previous_start = _period_start(previous_end, fortnight)
        if not closed:
            previous_end = min(previous_end, previous_start + (end - start))
        return (start, end), (previous_start, previous_end)

    if preset == "Personalizado":
        if not selection or len(selection) != 2 or selection[0] > selection[1]:
            raise ValueError("Selecione um intervalo válido com início e fim.")
        start, end = selection
    elif preset in ("Últimos 15 dias", "Últimos 30 dias"):
        days = 15 if preset == "Últimos 15 dias" else 30
        start, end = today - timedelta(days=days - 1), today
    else:
        raise ValueError(f"Período desconhecido: {preset}")
    previous_end = start - DAY
    return (start, end), (previous_end - (end - start), previous_end)
