"""Normalização para leitura e indicadores do painel."""

from datetime import time, timedelta
import re

import pandas as pd

from assistencia.dados.agendamentos import DURATION, SCHEDULED_DATE, STATUS_EVENTS
from assistencia.dados.schema import internal_name
from assistencia.dados.tiflux import CHAT_DATE_COLUMNS, CHAT_NUMERIC_COLUMNS, TICKET_DATE_COLUMNS, TICKET_NUMERIC_COLUMNS, tiflux_numbers


OPERATION_TYPES = {
    "agendamento": "Agendamentos",
    "instalacao": "Instalações",
    "atendimento": "Atendimentos técnicos",
}


def dates(series):
    text = series.astype("string").str.strip()
    iso = text.str.match(r"^\d{4}-\d{2}-\d{2}", na=False)
    result = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    result.loc[iso] = pd.to_datetime(text.loc[iso], errors="coerce", format="mixed")
    result.loc[~iso] = pd.to_datetime(text.loc[~iso], errors="coerce", dayfirst=True, format="mixed")
    return result


def prepare_support(frame):
    results = []
    for kind, date_columns, numeric_columns, main_date in (
        ("ticket", TICKET_DATE_COLUMNS, TICKET_NUMERIC_COLUMNS, "aberto_em"),
        ("chat", CHAT_DATE_COLUMNS, CHAT_NUMERIC_COLUMNS, "iniciado_em"),
    ):
        result = frame.loc[frame["tipo_registro"].eq(kind)].copy()
        for column in date_columns:
            result[column] = dates(result[column])
        for column in numeric_columns:
            result[column] = tiflux_numbers(result[column])
        for column in ("status", "sla_atendimento", "sla_solucao"):
            result[column] = result[column].astype("string").str.strip().str.upper().replace("NÃO", "NAO")
        result["data_operacional"] = result[main_date]
        results.append(result)
    return tuple(results)


def _minutes(value):
    if isinstance(value, timedelta):
        return value.total_seconds() / 60
    if isinstance(value, time):
        return value.hour * 60 + value.minute + value.second / 60
    if value is None or pd.isna(value):
        return None
    match = re.fullmatch(r"(\d+):([0-5]\d)(?::([0-5]\d))?", str(value).strip())
    if match:
        return int(match[1]) * 60 + int(match[2]) + int(match[3] or 0) / 60
    return None


def prepare_operations(frame):
    result = frame.copy()
    scheduling = result["tipo_registro"].eq("agendamento")
    result["tipo"] = result["tipo_registro"].map(OPERATION_TYPES)
    result["data_operacional"] = dates(result["data"])
    result.loc[scheduling, "data_operacional"] = dates(result.loc[scheduling, internal_name(SCHEDULED_DATE)])
    result["situacao"] = result["status"].astype("string").str.strip().replace("", pd.NA).fillna("Não informado")
    categories = {"concluido": "Concluído", "cancelado": "Cancelado", "reagendar": "Reagendar"}
    result["situacao"] = result["situacao"].map(lambda value: categories.get(internal_name(value), value))
    result.loc[scheduling, "situacao"] = "Agendado"
    for column, status in reversed(STATUS_EVENTS):
        result.loc[scheduling & dates(result[internal_name(column)]).notna(), "situacao"] = status

    result["duracao_min"] = result["duracao"].map(_minutes)
    result.loc[scheduling, "duracao_min"] = result.loc[scheduling, internal_name(DURATION)].map(_minutes)
    for first, second, target in (("tecnico", "agendado_com", "responsavel_operacional"),
                                  ("plano", "plano_contratado", "plano_operacional")):
        result[target] = result[first].where(~scheduling, result[second])
    # Dados operacionais sem data e linhas de fórmula da base anterior permanecem na planilha.
    return result.loc[result["data_operacional"].notna() & result["tipo"].notna()].copy()


def between(frame, bounds):
    if bounds is None:
        return frame
    start, end = bounds
    dates_in_frame = frame["data_operacional"]
    return frame.loc[dates_in_frame.ge(pd.Timestamp(start)) & dates_in_frame.lt(pd.Timestamp(end) + timedelta(days=1))]


def filter_values(frame, filters):
    for name, selected in filters.items():
        if selected:
            values = frame[name].astype("string").str.strip().fillna("").replace("", "Não informado")
            frame = frame.loc[values.isin(selected)]
    return frame


def filter_options(frame, name):
    values = frame[name].astype("string").str.strip().fillna("").replace("", "Não informado")
    return sorted(values.unique(), key=str.casefold)


def sla(frame, field):
    status = frame[field]
    met = int(status.eq("SIM").sum())
    assessed = int(status.isin(["SIM", "NAO"]).sum())
    return met, assessed
