"""Extrai valores tipados e reconcilia a migração célula por célula."""

import argparse
import json
import math
import sys
from collections import Counter
from datetime import date, time, timedelta
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import to_excel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistencia.dados.schema import (  # noqa: E402
    IMPORT_COLUMNS, IMPORTS_SHEET, NEXTQS_SOURCE, OPERATIONS_SHEET, OPERATION_META,
    SUPPORT_META, SUPPORT_SHEET, internal_name,
)

SOURCES = {
    "agendamentos_nextqs": (OPERATIONS_SHEET, "agendamento"),
    "instalacoes": (OPERATIONS_SHEET, "instalacao"),
    "atendimentos": (OPERATIONS_SHEET, "atendimento"),
    "tiflux-ticket": (SUPPORT_SHEET, "ticket"),
    "tiflux-chat": (SUPPORT_SHEET, "chat"),
}


def workbook_value(value, epoch):
    if isinstance(value, (date, time, timedelta)):
        return to_excel(value, epoch)
    return value


def build_manifest(source):
    original = load_workbook(source)
    cached = load_workbook(source, data_only=True)
    if set(original.sheetnames) != set(SOURCES):
        raise ValueError("As abas da base não correspondem ao inventário da migração.")
    result = {
        sheet: {"headers": list(headers), "rows": [], "formats": [], "formulas": []}
        for sheet, headers in ((OPERATIONS_SHEET, OPERATION_META), (SUPPORT_SHEET, SUPPORT_META),
                               (IMPORTS_SHEET, IMPORT_COLUMNS))
    }
    inventory = {}
    for source_name, (target, kind) in SOURCES.items():
        sheet = original[source_name]
        output = result[target]
        column_names = [internal_name(cell.value) for cell in sheet[1]]
        if len(column_names) != len(set(column_names)) or set(column_names) & set(OPERATION_META + SUPPORT_META):
            raise ValueError(f"Colunas ambíguas em {source_name}.")
        link_columns = {column_names[cell.column - 1] for row in sheet.iter_rows(min_row=2)
                        for cell in row if cell.hyperlink}
        for name in [*column_names, *(f"link_{column}" for column in sorted(link_columns))]:
            if name not in output["headers"]:
                output["headers"].append(name)
        counts = Counter()
        for row in sheet.iter_rows(min_row=2):
            if not any(cell.value is not None for cell in row):
                continue
            counts["linhas"] += 1
            original_row = row[0].row
            new_row = len(output["rows"]) + 2
            record = {"tipo_registro": kind, "origem_registro": source_name, "linha_origem": original_row}
            if target == OPERATIONS_SHEET:
                record.update(registro_id=f"{source_name}:{original_row}", empresa=NEXTQS_SOURCE)
            for name, cell in zip(column_names, row):
                entry = cell.value
                if cell.data_type == "f":
                    if name != "duracao" or entry != f"=C{original_row}-B{original_row}":
                        raise ValueError(f"Fórmula não mapeada em {source_name}!{cell.coordinate}.")
                    end = get_column_letter(output["headers"].index("termino") + 1)
                    start = get_column_letter(output["headers"].index("inicio") + 1)
                    output["formulas"].append([new_row, name, f"={end}{new_row}-{start}{new_row}"])
                    counts["formulas"] += 1
                    entry = cached[source_name][cell.coordinate].value
                record[name] = workbook_value(entry, original.epoch)
                if entry is not None and cell.number_format != "General":
                    output["formats"].append([new_row, name, cell.number_format])
                if cell.hyperlink:
                    link = cell.hyperlink.target or cell.hyperlink.location
                    record[f"link_{name}"] = link
                    counts["links"] += 1
            output["rows"].append(record)
        inventory[source_name] = dict(counts)
    return result, inventory


def verify(migrated, manifest):
    saved = load_workbook(migrated)
    cached = load_workbook(migrated, data_only=True)
    if saved.sheetnames != list(manifest):
        raise ValueError("Abas exportadas diferentes do esquema.")
    for name, expected in manifest.items():
        sheet = saved[name]
        headers = expected["headers"]
        if tuple(headers) != tuple(cell.value for cell in sheet[1]):
            raise ValueError(f"Cabeçalhos divergentes em {name}.")
        if sheet.max_row != len(expected["rows"]) + 1:
            raise ValueError(f"Quantidade de linhas divergente em {name}.")
        formulas = {(row, col): formula for row, col, formula in expected["formulas"]}
        for row_no, expected_row in enumerate(expected["rows"], 2):
            for col_no, col in enumerate(headers, 1):
                cell = sheet.cell(row_no, col_no)
                expected_value = expected_row.get(col)
                if (row_no, col) in formulas:
                    if cell.value != formulas[row_no, col]:
                        raise ValueError(f"Fórmula divergente em {name}!{cell.coordinate}.")
                    cell = cached[name][cell.coordinate]
                actual_value = workbook_value(cell.value, saved.epoch)
                equal = (
                    (actual_value in ("", None) and expected_value in ("", None))
                    or (actual_value == expected_value and isinstance(actual_value, bool) == isinstance(expected_value, bool))
                )
                if isinstance(actual_value, (int, float)) and not isinstance(actual_value, bool):
                    if isinstance(expected_value, (int, float)) and not isinstance(expected_value, bool):
                        equal = math.isclose(actual_value, expected_value, rel_tol=0, abs_tol=1e-8)
                if not equal:
                    raise ValueError(
                        f"Valor divergente em {name}!{cell.coordinate} "
                        f"({type(expected_value).__name__} vs {type(actual_value).__name__})."
                    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    manifest, inventory = build_manifest(args.source)
    if args.manifest:
        args.manifest.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    if args.verify:
        verify(args.verify, manifest)
        print("Todos os valores, fórmulas e destinos de links conferidos.")
    print(json.dumps(inventory, ensure_ascii=False))


if __name__ == "__main__":
    main()
