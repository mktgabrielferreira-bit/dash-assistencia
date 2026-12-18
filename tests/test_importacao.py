from copy import deepcopy
import csv
from io import BytesIO, StringIO
import unittest

from openpyxl import Workbook

from assistencia.dados.agendamentos import NEXTQS_COLUMNS
from assistencia.dados.importacao import import_file
from assistencia.dados.schema import (
    IMPORT_COLUMNS, IMPORTS_SHEET, NEXTQS_SOURCE, OPERATION_META, OPERATIONS_SHEET,
    SUPPORT_META, SUPPORT_SHEET, TIFLUX_SOURCE, internal_name,
)
from assistencia.dados.tiflux import CHAT_COLUMNS, TICKET_COLUMNS


class Sheet:
    def __init__(self, sheet_id, headers):
        self.id = sheet_id
        self.values = [list(headers)]
        self.row_count = 2
        self.col_count = len(headers)

    def get_all_values(self, **_):
        return deepcopy(self.values)

    def row_values(self, row):
        return list(self.values[row - 1])

    def add(self, record):
        self.values.append([record.get(header, "") for header in self.values[0]])

    def data(self):
        return [dict(zip(self.values[0], row)) for row in self.values[1:]]


class Spreadsheet:
    def __init__(self):
        self.sheets = {
            OPERATIONS_SHEET: Sheet(1, [*OPERATION_META, *map(internal_name, NEXTQS_COLUMNS), "observacao", "duracao"]),
            SUPPORT_SHEET: Sheet(2, [*SUPPORT_META, *dict.fromkeys([*TICKET_COLUMNS, *CHAT_COLUMNS]), "nota_legado"]),
            IMPORTS_SHEET: Sheet(3, IMPORT_COLUMNS),
        }
        self.calls = []
        self.reject = False

    def worksheet(self, name):
        return self.sheets[name]

    def batch_update(self, body):
        self.calls.append(deepcopy(body))
        if self.reject:
            raise RuntimeError("Lote rejeitado.")
        by_id = {sheet.id: sheet for sheet in self.sheets.values()}
        for request in body["requests"]:
            if "appendDimension" in request:
                entry = request["appendDimension"]
                sheet = by_id[entry["sheetId"]]
                attr = "row_count" if entry["dimension"] == "ROWS" else "col_count"
                setattr(sheet, attr, getattr(sheet, attr) + entry["length"])
                continue
            update = request["updateCells"]
            start = update["start"]
            sheet = by_id[start["sheetId"]]
            for row_index, row in enumerate(update["rows"], start["rowIndex"]):
                while len(sheet.values) <= row_index:
                    sheet.values.append([])
                cells = sheet.values[row_index]
                for col_index, cell in enumerate(row["values"], start["columnIndex"]):
                    self.assert_within_size(sheet, row_index, col_index)
                    while len(cells) <= col_index:
                        cells.append("")
                    assert "formulaValue" not in cell.get("userEnteredValue", {})
                    cells[col_index] = next(iter(cell.get("userEnteredValue", {}).values()), "")

    @staticmethod
    def assert_within_size(sheet, row, col):
        assert row < sheet.row_count and col < sheet.col_count


def nextqs_csv(*records):
    handle = StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=NEXTQS_COLUMNS)
    writer.writeheader()
    writer.writerows(records)
    return handle.getvalue().encode()


def tiflux_xlsx(tickets=(), chats=()):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, columns, records in (("Tickets", TICKET_COLUMNS, tickets), ("Chats", CHAT_COLUMNS, chats)):
        sheet = workbook.create_sheet(name)
        sheet.append(columns)
        for record in records:
            sheet.append([record.get(column) for column in columns])
    content = BytesIO()
    workbook.save(content)
    return content.getvalue()


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.base = Spreadsheet()
        self.booking = {
            "Unidade": "Unidade 1", "Agenda": "Operação",
            "Reservado em": "01/12/2026 09:00", "Reservado para": "02/12/2026 11:00",
            "Cliente": "Cliente A", "Observações Gerais": "=texto literal",
        }

    def nextqs(self, *records):
        return import_file(self.base, NEXTQS_SOURCE, "agenda.csv", nextqs_csv(*records))

    def tiflux(self, tickets=(), chats=()):
        return import_file(self.base, TIFLUX_SOURCE, "suporte.xlsx", tiflux_xlsx(tickets, chats))

    def test_nextqs_merges_reservation_and_attendance_preserving_history(self):
        sheet = self.base.worksheet(OPERATIONS_SHEET)
        sheet.add({"tipo_registro": "instalacao", "empresa": "Outra empresa", "duracao": "=C2-B2"})
        self.assertEqual(self.nextqs(self.booking, self.booking).inseridos, 1)
        self.assertEqual(self.nextqs(self.booking).ignorados, 1)
        attendance = {**self.booking, "Fila": "Atendimento", "Senha": "N0042",
                      "Gerado em": "02/12/2026 11:00", "Finalizado em": "02/12/2026 11:40"}
        self.assertEqual(self.nextqs(attendance).atualizados, 1)
        self.assertEqual(self.nextqs(self.booking).ignorados, 1)
        self.assertEqual(len(sheet.data()), 2)
        self.assertEqual(sheet.data()[0]["duracao"], "=C2-B2")
        self.assertEqual(sheet.data()[1]["senha"], "N0042")
        self.assertEqual(sheet.data()[1]["observacoes_gerais"], "=texto literal")
        self.assertEqual(len(self.base.worksheet(IMPORTS_SHEET).data()), 4)

    def test_tiflux_upsert_preserves_unprovided_values_and_ignores_old_snapshot(self):
        tickets = [{"ticket_id": "0012", "status": "ABERTO", "aberto_em": "2026-12-01 09:00:00",
                    "referencia_em": "2026-12-01 18:00:00", "descricao_resumida": "Descrição"}]
        chats = [{"chat_id": "7", "ticket_id": "12", "status": "FECHADO", "iniciado_em": "01/12/2026 09:30"}]
        first = self.tiflux(tickets * 2, chats)
        self.assertEqual((first.inseridos, first.ignorados), (2, 1))
        sheet = self.base.worksheet(SUPPORT_SHEET)
        sheet.values[1].extend([""] * (len(sheet.values[0]) - len(sheet.values[1])))
        sheet.values[1][sheet.values[0].index("nota_legado")] = "Nota anterior"
        self.assertEqual(self.tiflux(tickets, chats).ignorados, 2)
        newer = [{**tickets[0], "status": "FECHADO", "descricao_resumida": "",
                  "referencia_em": "2026-12-02 18:00:00"}]
        self.assertEqual(self.tiflux(newer).atualizados, 1)
        self.assertEqual(self.tiflux(tickets).ignorados, 1)
        self.assertEqual(len(sheet.data()), 2)
        self.assertEqual(sheet.data()[0]["status"], "FECHADO")
        self.assertEqual(sheet.data()[0]["descricao_resumida"], "Descrição")
        self.assertEqual(sheet.data()[0]["nota_legado"], "Nota anterior")

    def test_tiflux_accepts_comma_decimal_without_rewriting_equivalent_history(self):
        original = {"ticket_id": "12", "status": "ABERTO", "duracao_util_min": "1.230,50"}
        sheet = self.base.worksheet(SUPPORT_SHEET)
        sheet.add({**original, "tipo_registro": "ticket"})
        self.assertEqual(self.tiflux([{**original, "duracao_util_min": "1230.5"}]).ignorados, 1)
        self.assertEqual(sheet.data()[0]["duracao_util_min"], "1.230,50")
        self.assertEqual(self.tiflux([{**original, "duracao_util_min": "1230,75"}]).atualizados, 1)
        self.assertEqual(sheet.data()[0]["duracao_util_min"], 1230.75)

    def test_invalid_files_and_conflicts_do_not_send_any_batch(self):
        with self.assertRaises(ValueError):
            import_file(self.base, NEXTQS_SOURCE, "agenda.csv", b"Cliente,Senha\nA,B\n")
        with self.assertRaises(ValueError):
            self.nextqs(self.booking, {**self.booking, "Cliente": "Divergente"})
        with self.assertRaises(ValueError):
            self.tiflux([{"ticket_id": "7", "status": "ABERTO"}, {"ticket_id": "7", "status": "FECHADO"}])
        with self.assertRaises(ValueError):
            import_file(self.base, TIFLUX_SOURCE, "suporte.xlsx", b"nao-e-xlsx")
        self.assertEqual(self.base.calls, [])

    def test_batch_contains_data_and_audit_and_propagates_failure(self):
        self.base.reject = True
        with self.assertRaises(RuntimeError):
            self.nextqs(self.booking)
        self.assertEqual(len(self.base.calls), 1)
        requests = self.base.calls[0]["requests"]
        self.assertEqual({r["updateCells"]["start"]["sheetId"] for r in requests if "updateCells" in r}, {1, 3})
        self.assertFalse(self.base.worksheet(OPERATIONS_SHEET).data())
        self.assertFalse(self.base.worksheet(IMPORTS_SHEET).data())


if __name__ == "__main__":
    unittest.main()
