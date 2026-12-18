"""Importação do relatório detalhado de atendimento do NextQS."""

import csv
import io
import re
import unicodedata
from datetime import datetime

from assistencia.dados.schema import InvalidImport


NEXTQS_COLUMNS = (
    "Unidade", "Fila", "Senha", "Cliente", "Gerado em", "Gerado por",
    "Chamado em", "Chamado por", "Chamada Direta", "Rechamadas", "Ponto de Atendimento",
    "Iniciado em", "Finalizado em", "No show em", "No show por",
    "Encaminhado de", "Encaminhado para", "Encaminhado por", "Satisfação (CSAT)",
    "Agenda", "Reservado em", "Reservado para", "Usuário da Reserva", "Reservado por",
    "Qtd de Grupo de Reserva", "Reserva Confirmada em", "Check-in da Reserva em",
    "Check-in da Reserva por", "Reserva Cancelada em", "Reserva Cancelada por",
    "Tempo de Espera (HH:mm)", "Tempo de Atendimento (HH:mm)", "Tipo de Instalação",
    "Observações Gerais", "Razão Social", "UF", "Cidade", "Plano Contratado",
    "Vendedor NextQS", "CNPJ", "Código de Venda", "Código de Instalação", "Emissor de Senhas",
    "Emissor do Cliente", "Quantidade de Emissores", "Player", "Player do Cliente",
    "Quantidade de Players", "Agendado com", "CDN",
)
SCHEDULED_DATE = "Reservado para"
DURATION = "Tempo de Atendimento (HH:mm)"
ATTENDANCE_KEY = ("Unidade", "Fila", "Senha", "Gerado em")
RESERVATION_KEY = ("Unidade", "Agenda", "Reservado em", SCHEDULED_DATE)
STATUS_EVENTS = (
    ("Reserva Cancelada em", "Cancelado"),
    ("No show em", "Não compareceu"),
    ("Finalizado em", "Finalizado"),
    ("Iniciado em", "Em atendimento"),
    ("Check-in da Reserva em", "Check-in registrado"),
    ("Reserva Confirmada em", "Confirmado"),
)
DATE_COLUMNS = {"Gerado em", "Reservado em", "Chamado em", SCHEDULED_DATE, *(column for column, _ in STATUS_EVENTS)}
REQUIRED_COLUMNS = set(NEXTQS_COLUMNS)
DURATION_COLUMNS = {DURATION, "Tempo de Espera (HH:mm)"}


def _clean(value: str) -> str:
    value = value.strip()
    return "" if value in {"-", "--", "—"} else value


def _headers(values: list[str]) -> list[str]:
    return [unicodedata.normalize("NFC", field.strip()) for field in values]


def report_datetime(value: str) -> datetime | None:
    value = _clean(value)
    if not value:
        return None
    for pattern in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            continue
    raise ValueError("Use uma data e hora válidas.")


def report_minutes(value: str) -> int | None:
    value = _clean(value)
    if not value:
        return None
    parts = re.fullmatch(r"(\d+):([0-5]\d)", value)
    if parts is None:
        raise ValueError("Use uma duração no formato HH:mm.")
    hours, minutes = map(int, parts.groups())
    return hours * 60 + minutes


def _key(row: dict[str, str], columns: tuple[str, ...]) -> tuple[str, ...] | None:
    values = [_clean(row.get(column, "")) for column in columns]
    if not all(values):
        return None
    return tuple(
        report_datetime(value).isoformat() if column in DATE_COLUMNS else value
        for column, value in zip(columns, values)
    )


def _identity(row: dict[str, str]) -> tuple[str, ...]:
    attendance = _key(row, ATTENDANCE_KEY)
    if attendance is not None:
        return ("atendimento", *attendance)
    reservation = _key(row, RESERVATION_KEY)
    if reservation is not None:
        return ("reserva", *reservation)
    raise ValueError("preencha os dados de identificação do atendimento ou da reserva.")


def parse_agendamentos_csv(content: bytes) -> tuple[list[str], list[dict[str, str]], int]:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16")
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252")

    try:
        first_line = next((line for line in text.splitlines() if line.strip()), "")
        separators = (",", ";", "\t")
        delimiter = max(
            separators,
            key=lambda sep: len(REQUIRED_COLUMNS.intersection(_headers(next(csv.reader([first_line], delimiter=sep))))),
        )
        reader = csv.reader(io.StringIO(text.lstrip(), newline=""), delimiter=delimiter, strict=True)
        headers = _headers(next(reader, []))
        if not headers or "" in headers or len(headers) != len(set(headers)):
            raise ValueError("O CSV precisa ter cabeçalhos preenchidos e únicos.")
        missing = sorted(REQUIRED_COLUMNS.difference(headers))
        if missing:
            raise ValueError("Colunas obrigatórias ausentes: " + ", ".join(missing) + ".")

        if set(headers) - REQUIRED_COLUMNS:
            raise ValueError("O CSV possui colunas extras que não fazem parte do modelo NextQS.")

        records = {}
        repeated = received = 0
        for values in reader:
            if not any(value.strip() for value in values):
                continue
            line = reader.line_num
            received += 1
            try:
                if len(values) != len(headers):
                    raise ValueError("quantidade de campos diferente do cabeçalho.")
                record = dict(zip(headers, map(_clean, values)))
                for column in sorted(DATE_COLUMNS | DURATION_COLUMNS):
                    try:
                        if column in DURATION_COLUMNS:
                            report_minutes(record[column])
                        else:
                            report_datetime(record[column])
                    except ValueError as exc:
                        raise ValueError(f"coluna {column}: {exc}") from exc
                identity = _identity(record)
                if identity in records and records[identity] != record:
                    raise ValueError("o arquivo contém versões diferentes do mesmo registro.")
            except ValueError as exc:
                rejected = received + sum(any(value.strip() for value in row) for row in reader)
                raise InvalidImport(f"Linha {line}: {exc}", rejected) from exc
            if identity in records:
                repeated += 1
                continue
            records[identity] = record
    except csv.Error as exc:
        raise ValueError("A estrutura do CSV está inválida.") from exc

    if not records:
        raise ValueError("O CSV não contém registros para importar.")
    return headers, list(records.values()), repeated
