"""Importação do relatório detalhado de atendimento do NextQS."""

import csv
import io
import re
import unicodedata
from collections import defaultdict
from datetime import datetime
from itertools import groupby
from threading import Lock

import gspread
from gspread.utils import rowcol_to_a1


AGENDA_SHEET = "agendamentos_nextqs"
AGENDA_VIEW = "AGENDAMENTOS NEXTQS"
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
DATE_COLUMNS = {"Gerado em", "Reservado em", SCHEDULED_DATE, *(column for column, _ in STATUS_EVENTS)}
REQUIRED_COLUMNS = set(ATTENDANCE_KEY + RESERVATION_KEY) | {DURATION, *DATE_COLUMNS}
_IMPORT_LOCK = Lock()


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

        records = {}
        repeated = 0
        for values in reader:
            if not any(value.strip() for value in values):
                continue
            line = reader.line_num
            if len(values) != len(headers):
                raise ValueError(f"Linha {line}: quantidade de campos diferente do cabeçalho.")
            record = dict(zip(headers, map(_clean, values)))
            for column in sorted(DATE_COLUMNS | {DURATION}):
                try:
                    if column == DURATION:
                        report_minutes(record[column])
                    else:
                        report_datetime(record[column])
                except ValueError as exc:
                    raise ValueError(f"Linha {line}, coluna {column}: {exc}") from exc
            try:
                identity = _identity(record)
            except ValueError as exc:
                raise ValueError(f"Linha {line}: {exc}") from exc
            if identity in records:
                if records[identity] != record:
                    raise ValueError(f"Linha {line}: o arquivo contém versões diferentes do mesmo registro.")
                repeated += 1
                continue
            records[identity] = record
    except csv.Error as exc:
        raise ValueError("A estrutura do CSV está inválida.") from exc

    if not records:
        raise ValueError("O CSV não contém registros para importar.")
    return headers, list(records.values()), repeated


def upsert_agendamentos(spreadsheet, incoming_headers: list[str], incoming: list[dict[str, str]]) -> dict[str, int]:
    # Streamlit pode executar duas importações em sessões diferentes no mesmo processo.
    with _IMPORT_LOCK:
        try:
            sheet = spreadsheet.worksheet(AGENDA_SHEET)
        except gspread.WorksheetNotFound:
            sheet = spreadsheet.add_worksheet(
                title=AGENDA_SHEET,
                rows=max(1000, len(incoming) + 1),
                cols=len(incoming_headers),
            )
        return _write_agendamentos(sheet, incoming_headers, incoming)


def _value_update(row: int, column: int, values: list[list[str]]) -> dict:
    start = rowcol_to_a1(row, column)
    end = rowcol_to_a1(row + len(values) - 1, column + len(values[0]) - 1)
    return {"range": f"{start}:{end}", "values": values}


def _write_agendamentos(sheet, incoming_headers: list[str], incoming: list[dict[str, str]]) -> dict[str, int]:
    existing = sheet.get_all_values()
    headers = _headers(existing[0] if existing else [])
    while headers and not headers[-1]:
        headers.pop()
    named = [column for column in headers if column]
    if len(named) != len(set(named)):
        raise ValueError("A aba agendamentos_nextqs contém cabeçalhos duplicados.")

    by_identity = {}
    by_booking = defaultdict(list)
    for number, values in enumerate(existing[1:], start=2):
        if not any(value.strip() for value in values):
            continue
        record = dict(zip(headers, values))
        try:
            identity = _identity(record)
            booking = _key(record, RESERVATION_KEY)
        except ValueError as exc:
            raise ValueError(f"Aba {AGENDA_SHEET}, linha {number}: {exc}") from exc
        if identity in by_identity:
            raise ValueError(f"A aba {AGENDA_SHEET} já contém um registro duplicado na linha {number}.")
        by_identity[identity] = (number, record)
        if booking:
            by_booking[booking].append(identity)

    added_headers = [column for column in incoming_headers if column not in headers]
    all_headers = headers + added_headers
    updates = []
    if added_headers:
        updates.append(_value_update(1, len(headers) + 1, [added_headers]))

    # Grava só as colunas do relatório. Colunas manuais, inclusive fórmulas, são preservadas.
    incoming_set = set(incoming_headers)
    column_blocks = [
        list(block)
        for present, block in groupby(enumerate(all_headers, start=1), key=lambda pair: pair[1] in incoming_set)
        if present
    ]
    incoming_bookings = defaultdict(int)
    for record in incoming:
        booking = _key(record, RESERVATION_KEY)
        if booking:
            incoming_bookings[booking] += 1

    new_records = []
    matched_rows = set()
    counts = {"inseridos": 0, "atualizados": 0, "inalterados": 0}
    for record in incoming:
        identity = _identity(record)
        match = by_identity.get(identity)
        if match is None:
            booking = _key(record, RESERVATION_KEY)
            matches = by_booking.get(booking, [])
            # Uma reserva pode ganhar uma senha depois. Só reconcilia o vínculo quando é inequívoco.
            if incoming_bookings[booking] == 1 and len(matches) == 1:
                previously = matches[0]
                if identity[0] != previously[0]:
                    match = by_identity[previously]
                    if identity[0] == "reserva":
                        record = {**record, **{field: match[1][field] for field in ATTENDANCE_KEY}}

        if match is None:
            new_records.append(record)
            counts["inseridos"] += 1
            continue

        number, previous = match
        if number in matched_rows:
            raise ValueError(f"Dois registros do CSV correspondem à linha {number} da aba {AGENDA_SHEET}.")
        matched_rows.add(number)
        if all(_clean(previous.get(column, "")) == record[column] for column in incoming_headers):
            counts["inalterados"] += 1
            continue
        counts["atualizados"] += 1
        for block in column_blocks:
            updates.append(_value_update(number, block[0][0], [[record[column] for _, column in block]]))

    first_new_row = max(len(existing) + 1, 2)
    if new_records:
        for block in column_blocks:
            values = [[record[column] for _, column in block] for record in new_records]
            updates.append(_value_update(first_new_row, block[0][0], values))
    if updates:
        last_row = max(len(existing), first_new_row + len(new_records) - 1)
        if last_row > sheet.row_count or len(all_headers) > sheet.col_count:
            sheet.resize(rows=max(last_row, sheet.row_count), cols=max(len(all_headers), sheet.col_count))
        sheet.batch_update(updates, raw=True)
    return counts
