"""Indicadores analíticos das páginas de suporte e operação."""

from datetime import datetime
import re

import pandas as pd

from assistencia.relatorios import _minutes, dates, sla
from assistencia.dados.tiflux import tiflux_numbers


MISSING = {"", "-", "--", "—", "NA", "N/A", "NAN", "NULL", "NONE", "NAT", "<NA>"}
COMPLETED = {"Concluído", "Finalizado"}
INTERRUPTED = {"Cancelado", "Não compareceu"}
ACTIVE_BOOKING = {"Agendado", "Confirmado", "Check-in registrado", "Em atendimento"}
SLA_FIELDS = {
    "Atendimento": "sla_atendimento",
    "Solução": "sla_solucao",
}


def clean_text(series):
    values = series.astype("string").str.strip()
    return values.mask(values.str.upper().isin(MISSING))


def share(part, total):
    return 100 * part / total if total else None


def elapsed(start, end):
    minutes = (end - start).dt.total_seconds() / 60
    return minutes.where(minutes.ge(0))


def nonnegative(series):
    series = pd.to_numeric(series, errors="coerce")
    return series.where(series.ge(0) & series.lt(float("inf")))


def metric_row(label, values):
    values = nonnegative(values).dropna()
    return {
        "Indicador": label,
        "Registros": len(values),
        "Média": values.mean(),
        "Mediana": values.median(),
        "P90": values.quantile(0.9),
    }


def ticket_deadlines(tickets):
    reference = tickets["referencia_em"]
    opened = tickets["status"].eq("ABERTO").fillna(False)
    return pd.DataFrame({
        "idade_h": elapsed(tickets["aberto_em"], reference) / 60,
        "atendimento_vencido": opened & tickets["primeiro_atendimento_em"].isna() & tickets["vencimento_atendimento_em"].lt(reference),
        "solucao_vencida": opened & tickets["vencimento_solucao_em"].lt(reference),
        "estagio_vencido": opened & tickets["vencimento_estagio_em"].lt(reference),
    }, index=tickets.index)


def sla_results(tickets):
    rows = []
    for label, field in SLA_FIELDS.items():
        met, assessed = sla(tickets, field)
        pending = int(tickets[field].eq("EM_ANDAMENTO").sum())
        targets = tickets.loc[tickets[field].isin(["SIM", "NAO"]), "meta_sla_percentual"].dropna().unique()
        rows.append({
            "SLA": label, "Cumpridos": met, "Descumpridos": assessed - met, "Avaliados": assessed,
            "Em andamento": pending, "Sem resultado": len(tickets) - assessed - pending,
            "Cumprimento (%)": share(met, assessed), "Meta (%)": float(targets[0]) if len(targets) == 1 else None,
        })
    return pd.DataFrame(rows)


def sla_by_group(tickets, field):
    rows = []
    for value, group in tickets.groupby(field, sort=False, dropna=False):
        row = {"Grupo": value, "Chamados": len(group), "Abertos": int(group["status"].eq("ABERTO").sum())}
        for label, status_field in SLA_FIELDS.items():
            met, assessed = sla(group, status_field)
            row[f"SLA {label.lower()} (%)"] = share(met, assessed)
            row[f"{label} avaliados"] = assessed
        rows.append(row)
    return pd.DataFrame(rows)


def calendar_periods(series):
    days = (series.max() - series.min()).days if series.notna().any() else 0
    frequency = "D" if days <= 21 else "W-SUN" if days <= 120 else "M"
    return series.dt.to_period(frequency).dt.start_time


def sla_timeline(tickets):
    periods = calendar_periods(tickets["data_operacional"])
    frames = [
        sla_results(group).assign(Periodo=period)
        for period, group in tickets.groupby(periods, sort=True)
    ]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def chat_links(chats, ticket_ids):
    links = clean_text(chats["ticket_id"])
    return pd.Series("Sem ID de chamado", index=chats.index).mask(
        links.notna(), "ID ausente na base"
    ).mask(links.isin(ticket_ids), "Chamado encontrado")


def operation_outcomes(frame, dimension="tipo"):
    return (
        frame.assign(
            _success=frame["situacao"].isin(COMPLETED),
            _canceled=frame["situacao"].eq("Cancelado"),
            _absent=frame["situacao"].eq("Não compareceu"),
            _reschedule=frame["situacao"].eq("Reagendar"),
            _unknown=frame["situacao"].eq("Não informado"),
        )
        .groupby(dimension, dropna=False, sort=False)
        .agg(**{
            "Registros": ("situacao", "size"),
            "Concluídos": ("_success", "sum"),
            "Cancelados": ("_canceled", "sum"),
            "Não compareceram": ("_absent", "sum"),
            "A reagendar": ("_reschedule", "sum"),
            "Sem status": ("_unknown", "sum"),
            "Duração mediana (min)": ("duracao_min", "median"),
            "Com duração": ("duracao_min", "count"),
        })
        .reset_index()
        .assign(**{"Conclusão (%)": lambda df: df["Concluídos"] * 100 / df["Registros"]})
        .sort_values(["Registros", "Concluídos"], ascending=False, kind="stable")
    )


def booking_events(agenda):
    events = {
        "Confirmados": "reserva_confirmada_em",
        "Check-in registrado": "check_in_da_reserva_em",
        "Atendimento iniciado": "iniciado_em",
        "Atendimento finalizado": "finalizado_em",
        "Cancelamentos": "reserva_cancelada_em",
        "Não comparecimentos": "no_show_em",
    }
    return pd.DataFrame([
        {"Evento": label, "Registros": int(dates(agenda[field]).notna().sum())}
        for label, field in events.items() if field in agenda
    ])


def booking_times(agenda):
    empty = pd.Series(index=agenda.index, dtype="object")
    return pd.DataFrame([
        metric_row("Antecedência da reserva (h)",
                   elapsed(dates(agenda.get("reservado_em", empty)), agenda["data_operacional"]) / 60),
        metric_row("Espera registrada (min)",
                   agenda.get("tempo_de_espera_hh_mm", empty).map(_minutes)),
        metric_row("Duração dos finalizados (min)",
                   agenda.loc[agenda["situacao"].eq("Finalizado"), "duracao_min"]),
    ])


def recorded_values(series):
    text = clean_text(series).str.replace(r"^R\$\s*", "", regex=True).str.strip()
    return tiflux_numbers(text)


def find_records(frame, query, fields):
    query = query.strip()
    if not query:
        return frame
    matching = pd.Series(False, index=frame.index)
    for name in fields:
        if name in frame:
            matching |= frame[name].astype("string").str.contains(query, case=False, regex=False, na=False)
    return frame.loc[matching]


def operation_start(frame):
    """Combine the historic operation date with the recorded start time."""
    start = frame["inicio"].astype("string").str.strip()
    valid = start.str.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?", na=False)
    parts = start.loc[valid].str.count(":")
    times = start.loc[valid].where(parts.eq(2), start.loc[valid] + ":00")
    result = pd.Series(pd.NaT, index=frame.index, dtype="datetime64[ns]")
    result.loc[valid] = frame.loc[valid, "data_operacional"].dt.normalize() + pd.to_timedelta(times, errors="coerce")
    return result
