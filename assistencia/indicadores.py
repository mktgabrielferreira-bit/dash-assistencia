"""Indicadores do resumo por período de entrada de cada registro."""

from dataclasses import dataclass

import pandas as pd

from assistencia.analises import COMPLETED, INTERRUPTED, elapsed, nonnegative, share, ticket_deadlines
from assistencia.relatorios import OPERATION_TYPES, sla


@dataclass(frozen=True)
class Average:
    value: float | None
    count: int


@dataclass(frozen=True)
class Ratio:
    part: int
    total: int

    @property
    def percent(self):
        return share(self.part, self.total)


@dataclass
class Summary:
    volumes: dict[str, int]
    ratings: dict[str, Average]
    times: dict[str, Average]
    rates: dict[str, Ratio]
    attention: dict[str, int | None]

    @property
    def total(self):
        return sum(self.volumes.values())


def _average(series):
    valid = nonnegative(series).dropna()
    return Average(float(valid.mean()) if len(valid) else None, len(valid))


def _ratings(frame):
    scores = frame["avaliacao_nota"]
    return scores.where(scores.between(1, 5))


def summarize(operations, tickets, chats):
    """Os canais contam registros. Um chat pode estar vinculado a um chamado."""
    counts = operations["tipo"].value_counts()
    volumes = {
        "Chamados": len(tickets),
        "Chats": len(chats),
        **{label: int(counts.get(label, 0)) for label in OPERATION_TYPES.values()},
    }
    ticket_scores = _ratings(tickets)
    chat_scores = _ratings(chats)
    ratings = {
        "Geral": _average(pd.concat([ticket_scores, chat_scores], ignore_index=True)),
        "Chamados": _average(ticket_scores),
        "Chats": _average(chat_scores),
    }

    closed = tickets.loc[tickets["status"].eq("FECHADO")]
    accepted = chats.loc[chats["assumido_em"].notna()]
    completed = operations.loc[operations["situacao"].isin(COMPLETED)]
    times = {
        "1º atendimento": _average(elapsed(tickets["aberto_em"], tickets["primeiro_atendimento_em"])),
        "Fechamento": _average(elapsed(closed["aberto_em"], closed["fechado_em"])),
        "Espera no chat": _average(accepted["espera_util_min"]),
        "Duração do chat": _average(accepted["duracao_util_min"]),
    }
    for label in OPERATION_TYPES.values():
        times[label] = _average(completed.loc[completed["tipo"].eq(label), "duracao_min"])

    rates = {
        "Atendimento no prazo": Ratio(*sla(tickets, "sla_atendimento")),
        "Solução no prazo": Ratio(*sla(tickets, "sla_solucao")),
        "Chamados fechados": Ratio(len(closed), len(tickets)),
        "Chats assumidos": Ratio(len(accepted), len(chats)),
        "Operações concluídas": Ratio(len(completed), len(operations)),
    }
    opened = tickets.loc[tickets["status"].eq("ABERTO")]
    known = opened.dropna(subset=["referencia_em", "vencimento_solucao_em"])
    overdue = int(ticket_deadlines(known)["solucao_vencida"].sum()) if len(known) else None
    attention = {
        "Chamados em aberto": len(opened),
        "Com solução vencida": overdue if len(opened) else 0,
        "Chats cancelados": int(chats["status"].eq("CANCELADO").sum()),
        "Cancelamentos e faltas na operação": int(operations["situacao"].isin(INTERRUPTED).sum()),
        "Operações a reagendar": int(operations["situacao"].eq("Reagendar").sum()),
    }
    return Summary(volumes, ratings, times, rates, attention)


def volume_over_time(operations, tickets, chats, bounds):
    """Séries por data de entrada, incluindo intervalos sem movimento."""
    support = pd.concat([tickets["data_operacional"], chats["data_operacional"]], ignore_index=True)
    series = {"Suporte": support, "Operações": operations["data_operacional"]}
    if bounds is None:
        dates = pd.concat(series.values(), ignore_index=True).dropna()
        if dates.empty:
            return pd.DataFrame(), None
        bounds = dates.min().date(), dates.max().date()
    start, end = bounds
    days = (end - start).days + 1
    frequency = "D" if days <= 45 else "W-SUN" if days <= 140 else "M"
    periods = pd.period_range(start, end, freq=frequency)
    counts = pd.DataFrame({
        name: values.dt.to_period(frequency).value_counts().reindex(periods, fill_value=0)
        for name, values in series.items()
    })
    counts.index = periods.start_time
    counts.index = counts.index.where(counts.index >= pd.Timestamp(start), pd.Timestamp(start))
    return counts, frequency
