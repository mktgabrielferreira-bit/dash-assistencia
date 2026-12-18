"""Validação e gravação atômica das importações na base consolidada."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import json
from pathlib import PurePath
from threading import Lock
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

import gspread

from assistencia.dados.agendamentos import ATTENDANCE_KEY, NEXTQS_COLUMNS, RESERVATION_KEY, _identity, _key, parse_agendamentos_csv
from assistencia.dados.schema import (
    IMPORT_COLUMNS, IMPORTS_SHEET, NEXTQS_SOURCE, OPERATION_META, OPERATIONS_SHEET,
    SUPPORT_META, SUPPORT_SHEET, TIFLUX_SOURCE, internal_name,
)
from assistencia.dados.tiflux import (
    CHAT_COLUMNS, CHAT_NUMERIC_COLUMNS, TICKET_COLUMNS, TICKET_NUMERIC_COLUMNS,
    _canonical_identifier, _serialize_cell, load_and_validate_tiflux_xlsx, tiflux_number_text,
)


MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_XLSX_EXPANSION = 150 * 1024 * 1024
_WRITE_LOCK = Lock()
TIFLUX_NUMERIC = set(TICKET_NUMERIC_COLUMNS + CHAT_NUMERIC_COLUMNS)


@dataclass(frozen=True)
class ImportResult:
    inseridos: int
    atualizados: int
    ignorados: int
    rejeitados: int = 0
    avisos: tuple[str, ...] = ()


def _snapshot(spreadsheet, name, required):
    try:
        sheet = spreadsheet.worksheet(name)
    except gspread.WorksheetNotFound as exc:
        raise ValueError(f"A aba {name} está ausente. Configure a nova planilha principal.") from exc
    values = sheet.get_all_values(value_render_option="UNFORMATTED_VALUE", date_time_render_option="FORMATTED_STRING")
    headers = list(values[0]) if values else []
    while headers and headers[-1] == "":
        headers.pop()
    if not set(required).issubset(headers) or len(headers) != len(set(headers)) or "" in headers:
        raise ValueError(f"O cabeçalho da aba {name} é incompatível com a base migrada.")
    if any(len(row) > len(headers) for row in values[1:]):
        raise ValueError(f"A aba {name} possui dados em colunas sem cabeçalho.")
    rows = {number: dict(zip(headers, row)) for number, row in enumerate(values[1:], 2) if any(v != "" for v in row)}
    return sheet, headers, rows, len(values) + 1


def _check_file(source, filename, content):
    suffix = ".csv" if source == NEXTQS_SOURCE else ".xlsx"
    if PurePath(filename).suffix.casefold() != suffix or not content or len(content) > MAX_FILE_SIZE:
        raise ValueError(f"Envie um arquivo {suffix} não vazio de até 20 MB.")
    if suffix == ".xlsx":
        try:
            with ZipFile(BytesIO(content)) as archive:
                entries = archive.infolist()
                if len(entries) > 5000 or sum(entry.file_size for entry in entries) > MAX_XLSX_EXPANSION:
                    raise ValueError("O arquivo XLSX excede o limite após descompactação.")
        except BadZipFile as exc:
            raise ValueError("O arquivo não é um XLSX válido.") from exc


def _string(value):
    return "" if value is None else str(value).strip()


def _same_value(left, right):
    return _string(left) == _string(right)


def _keep_nonempty(previous, new):
    return {key: value for key, value in new.items()
            if value not in (None, "") and not _same_value(previous.get(key), value)}


def _same_tiflux_number(left, right):
    try:
        return Decimal(str(tiflux_number_text(left))) == Decimal(str(tiflux_number_text(right)))
    except InvalidOperation:
        return False


def _nextqs_record(record):
    return {name: _string(record.get(internal_name(name))) for name in NEXTQS_COLUMNS}


def _plan_nextqs(spreadsheet, incoming, repeated):
    sheet, headers, existing, next_row = _snapshot(
        spreadsheet, OPERATIONS_SHEET, (*OPERATION_META, *map(internal_name, NEXTQS_COLUMNS))
    )
    identities = {}
    bookings = defaultdict(list)
    for number, row in existing.items():
        if row.get("tipo_registro") != "agendamento" or row.get("empresa") != NEXTQS_SOURCE:
            continue
        original = _nextqs_record(row)
        identity = _identity(original)
        if identity in identities:
            raise ValueError(f"O histórico NextQS possui identificação duplicada na linha {number}.")
        identities[identity] = number
        booking = _key(original, RESERVATION_KEY)
        if booking:
            bookings[booking].append((identity, number))

    incoming_bookings = Counter(_key(row, RESERVATION_KEY) for row in incoming)
    changes = {}
    matched = set()
    inserted = updated = 0
    ignored = repeated
    for row in incoming:
        identity = _identity(row)
        booking = _key(row, RESERVATION_KEY)
        number = identities.get(identity)
        if number is None and booking:
            candidates = [(key, n) for key, n in bookings.get(booking, []) if key[0] != identity[0]]
            if candidates:
                if len(candidates) != 1 or len(bookings[booking]) != 1 or incoming_bookings[booking] != 1:
                    raise ValueError("Há reservas com correspondência ambígua no histórico. O arquivo não foi gravado.")
                old_id, number = candidates[0]
                if identity[0] == "reserva" and old_id[0] == "atendimento":
                    old = _nextqs_record(existing[number])
                    row = {**row, **{key: old[key] for key in ATTENDANCE_KEY}}

        mapped = {internal_name(key): value for key, value in row.items()}
        if number is None:
            key = sha256(json.dumps([NEXTQS_SOURCE, *identity], ensure_ascii=False).encode()).hexdigest()
            changes[next_row] = {
                **mapped, "registro_id": f"nextqs:{key}", "tipo_registro": "agendamento",
                "empresa": NEXTQS_SOURCE, "origem_registro": "dados_nextqs",
            }
            next_row += 1
            inserted += 1
            continue
        if number in matched:
            raise ValueError(f"Dois registros do CSV correspondem à linha {number} da base.")
        matched.add(number)
        delta = _keep_nonempty(existing[number], mapped)
        if delta:
            changes[number] = delta
            updated += 1
        else:
            ignored += 1
    return sheet, headers, changes, ImportResult(inserted, updated, ignored)


def _reference(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    value = _string(value)
    for pattern in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _plan_tiflux(spreadsheet, parsed):
    sheet, headers, existing, next_row = _snapshot(
        spreadsheet, SUPPORT_SHEET, (*SUPPORT_META, *TICKET_COLUMNS, *CHAT_COLUMNS)
    )
    changes = {}
    inserted = updated = 0
    ignored = parsed.repeated
    for kind, field, data in (("ticket", "ticket_id", parsed.tickets), ("chat", "chat_id", parsed.chats)):
        id_rows = {}
        for number, record in existing.items():
            if record.get("tipo_registro") == kind:
                identity = _canonical_identifier(record.get(field), allow_missing=False, field=field)
                if identity in id_rows:
                    raise ValueError(f"O histórico Tiflux possui {field} duplicado na linha {number}.")
                id_rows[identity] = number

        columns = {column: internal_name(column) for column in data.columns}
        if len(set(columns.values())) != len(columns) or "" in columns.values() or set(columns.values()) & set(SUPPORT_META):
            raise ValueError("O XLSX possui colunas ambíguas ou reservadas.")
        headers.extend(name for name in columns.values() if name not in headers)
        for record in data.to_dict("records"):
            values = {columns[key]: _serialize_cell(value) for key, value in record.items()}
            number = id_rows.get(values[field])
            if number is None:
                changes[next_row] = {**values, "tipo_registro": kind, "origem_registro": "dados_tiflux"}
                next_row += 1
                inserted += 1
                continue

            old = existing[number]
            current_ref = _reference(old.get("referencia_em"))
            incoming_ref = _reference(values.get("referencia_em"))
            if current_ref and incoming_ref and incoming_ref < current_ref:
                ignored += 1
                continue
            delta = {key: value for key, value in _keep_nonempty(old, values).items()
                     if key not in TIFLUX_NUMERIC or not _same_tiflux_number(old.get(key), value)}
            if delta:
                changes[number] = delta
                updated += 1
            else:
                ignored += 1
    return sheet, headers, changes, ImportResult(inserted, updated, ignored, avisos=parsed.warnings)


def _cell(value):
    if value is None or value == "":
        return {}
    if isinstance(value, bool):
        return {"userEnteredValue": {"boolValue": value}}
    if isinstance(value, (int, float)):
        return {"userEnteredValue": {"numberValue": value}}
    return {"userEnteredValue": {"stringValue": str(value)}}


def _requests(sheet, headers, changes):
    if not changes:
        return []
    requests = []
    for dimension, current, needed in (("ROWS", sheet.row_count, max(changes)), ("COLUMNS", sheet.col_count, len(headers))):
        if needed > current:
            requests.append({"appendDimension": {"sheetId": sheet.id, "dimension": dimension, "length": needed - current}})
    positions = {header: index for index, header in enumerate(headers)}
    # Coalesce adjacent cells without touching fields omitted from the update.
    column_runs = defaultdict(list)
    for row_no, row in changes.items():
        cells = sorted((positions[key], _cell(value)) for key, value in row.items())
        first = last = cells[0][0]
        block = []
        for column, cell in cells:
            if column > last + 1:
                column_runs[first, len(block)].append((row_no, block))
                block = []
                first = column
            block.append(cell)
            last = column
        column_runs[first, len(block)].append((row_no, block))
    for (column, _width), rows in column_runs.items():
        rows.sort(key=lambda pair: pair[0])
        first = last = rows[0][0]
        block = []
        for row_no, values in rows:
            if row_no > last + 1:
                requests.append(_update(sheet.id, first, column, block))
                first = row_no
                block = []
            block.append({"values": values})
            last = row_no
        requests.append(_update(sheet.id, first, column, block))
    return requests


def _update(sheet_id, row, column, rows):
    return {
        "updateCells": {
            "start": {"sheetId": sheet_id, "rowIndex": row - 1, "columnIndex": column},
            "rows": rows, "fields": "userEnteredValue",
        }
    }


def import_file(spreadsheet, source, filename, content):
    """Validate the entire file before planning one Sheets batch for data and audit."""
    if source not in {NEXTQS_SOURCE, TIFLUX_SOURCE}:
        raise ValueError("Fonte de importação desconhecida.")
    _check_file(source, filename, content)
    if source == NEXTQS_SOURCE:
        _, records, repeated = parse_agendamentos_csv(content)
    else:
        parsed = load_and_validate_tiflux_xlsx(content)

    with _WRITE_LOCK:
        logs, log_headers, _, log_row = _snapshot(spreadsheet, IMPORTS_SHEET, IMPORT_COLUMNS)
        if source == NEXTQS_SOURCE:
            sheet, headers, changes, result = _plan_nextqs(spreadsheet, records, repeated)
        else:
            sheet, headers, changes, result = _plan_tiflux(spreadsheet, parsed)
            before = sheet.row_values(1)
            if len(headers) > len(before):
                changes[1] = {name: name for name in headers[len(before):]}
        audit = dict(
            importado_em=datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m-%d %H:%M:%S"),
            fonte=source, arquivo=PurePath(filename.replace("\\", "/")).name,
            inseridos=result.inseridos, atualizados=result.atualizados,
            ignorados=result.ignorados, rejeitados=result.rejeitados,
        )
        requests = _requests(sheet, headers, changes) + _requests(logs, log_headers, {log_row: audit})
        spreadsheet.batch_update({"requests": requests})
    return result
