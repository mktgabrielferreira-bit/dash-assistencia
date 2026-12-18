"""Indicadores do resumo por período de entrada de cada registro."""

from dataclasses import dataclass

import pandas as pd

from assistencia.analises import COMPLETED, INTERRUPTED, clean_text, elapsed, nonnegative, share, ticket_deadlines
from assistencia.dados.schema import internal_name
from assistencia.relatorios import OPERATION_TYPES, sla


@dataclass(frozen=True)
class Average:
    value: float | None
    count: int

    def combine(self, other):
        count = self.count + other.count
        total = (self.value or 0) * self.count + (other.value or 0) * other.count
        return Average(total / count if count else None, count)


@dataclass(frozen=True)
class ServiceGroup:
    label: str
    total: int
    completed: int
    duration: Average


@dataclass(frozen=True)
class ChannelGroup:
    label: str
    total: int
    closed: int
    response: Average
    resolution: Average
    rating: Average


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


def _category(frame, column):
    missing = pd.Series(index=frame.index, dtype="string")
    values = clean_text(frame.get(column, missing)).str.replace(r"\s+", " ", regex=True)
    return values.fillna("Sem classificação")


def _grouped(frame, labels):
    """Consolida diferenças de grafia e preserva o rótulo mais frequente."""
    keys = labels.map(internal_name)
    for key in keys.value_counts().index:
        mask = keys.eq(key)
        yield labels.loc[mask].value_counts().index[0], frame.loc[mask]


def service_metrics(label, frame):
    done = frame.loc[frame["situacao"].isin(COMPLETED)]
    return ServiceGroup(label, len(frame), len(done), _average(done["duracao_min"]))


def services_by_type(frame, column):
    labels = _category(frame, column)
    if column == "modalidade":
        names = {"remota": "Remota", "remoto": "Remota", "presencial": "Presencial",
                 "hibrida": "Híbrida", "hibrido": "Híbrida"}
        labels = labels.map(lambda value: names.get(internal_name(value), value))
    return [service_metrics(label, group) for label, group in _grouped(frame, labels)]


def channel_metrics(label, frame, *, chat):
    if chat:
        start, first, end = "iniciado_em", "primeira_mensagem_em", "finalizado_em"
    else:
        start, first, end = "aberto_em", "primeiro_atendimento_em", "fechado_em"
    closed = frame["status"].eq("FECHADO").fillna(False)
    response = elapsed(frame[start], frame[first])
    resolution = elapsed(frame[start], frame[end]).where(closed)
    return ChannelGroup(label, len(frame), int(closed.sum()), _average(response),
                        _average(resolution), _average(_ratings(frame)))


def support_channels(tickets, chats):
    chat = channel_metrics("Chats", chats, chat=True)
    ticket = channel_metrics("Tickets", tickets, chat=False)
    overall = ChannelGroup(
        "Geral", chat.total + ticket.total, chat.closed + ticket.closed,
        chat.response.combine(ticket.response), chat.resolution.combine(ticket.resolution),
        chat.rating.combine(ticket.rating),
    )
    return chat, ticket, overall


def channels_by_type(frame, *, chat, limit=None):
    labels = _category(frame, "item" if chat else "natureza")
    if limit:
        # Agrupar as linhas antes de calcular as médias mantém o peso de cada registro.
        keys = labels.map(internal_name)
        known = keys.ne("sem_classificacao")
        common = keys[known].value_counts().head(limit).index
        labels = labels.mask(known & ~keys.isin(common), "Demais tipos")
    groups = [channel_metrics(label, group, chat=chat) for label, group in _grouped(frame, labels)]
    return sorted(groups, key=lambda group: group.label in {"Demais tipos", "Sem classificação"})


def summarize(operations, tickets, chats):
    """Os canais contam registros. Um chat pode estar vinculado a um chamado."""
    counts = operations["tipo"].value_counts()
    volumes = {
        "Chamados": len(tickets),
        "Chats": len(chats),
        **{label: int(counts.get(label, 0)) for label in OPERATION_TYPES.values()},
    }
    ticket_scores = _average(_ratings(tickets))
    chat_scores = _average(_ratings(chats))
    ratings = {
        "Geral": ticket_scores.combine(chat_scores),
        "Chamados": ticket_scores,
        "Chats": chat_scores,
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
    series = {
        "Chats": chats["data_operacional"], "Tickets": tickets["data_operacional"],
        "Operações": operations["data_operacional"],
    }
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
