import unittest

import pandas as pd

from assistencia.analises import (
    booking_events, booking_times, chat_links, find_records, operation_outcomes, operation_start,
    recorded_values, sla_results, ticket_deadlines,
)


class SupportAnalyticsTests(unittest.TestCase):
    def test_sla_uses_only_final_results_and_keeps_the_denominator(self):
        rows = pd.DataFrame({
            "sla_atendimento": ["SIM", "NAO", "EM_ANDAMENTO", None],
            "sla_solucao": ["SIM", "SIM", "NAO", ""],
            "meta_sla_percentual": [95, 95, 90, 90],
        })
        table = sla_results(rows).set_index("SLA")
        self.assertEqual(table.loc["Atendimento", ["Cumprimento (%)", "Meta (%)"]].tolist(), [50, 95])
        self.assertEqual(table.loc["Atendimento", ["Avaliados", "Em andamento", "Sem resultado"]].tolist(), [2, 1, 1])
        self.assertAlmostEqual(table.loc["Solução", "Cumprimento (%)"], 200 / 3)
        self.assertTrue(pd.isna(table.loc["Solução", "Meta (%)"]))

    def test_only_open_cases_can_be_overdue_at_their_own_reference(self):
        table = pd.DataFrame({"status": ["ABERTO", "ABERTO", "FECHADO", "ABERTO"]})
        table["aberto_em"] = pd.Timestamp("2026-12-01 09:00")
        table["referencia_em"] = pd.to_datetime(["2026-12-01 13:00", "2026-12-01 10:00", "2026-12-01 13:00", None])
        table["primeiro_atendimento_em"] = pd.to_datetime([None, "2026-12-01 09:30", None, None])
        for item in ("atendimento", "solucao", "estagio"):
            table[f"vencimento_{item}_em"] = pd.Timestamp("2026-12-01 11:00")
        results = ticket_deadlines(table)
        self.assertEqual(results["atendimento_vencido"].tolist(), [True, False, False, False])
        self.assertEqual(results["solucao_vencida"].tolist(), [True, False, False, False])
        self.assertEqual(results.loc[0, "idade_h"], 4)

    def test_chat_reference_is_checked_against_the_whole_base(self):
        chats = pd.DataFrame({"ticket_id": ["12", "13", "-", None]})
        self.assertEqual(chat_links(chats, {"12"}).tolist(),
                         ["Chamado encontrado", "ID ausente na base", "Sem ID de chamado", "Sem ID de chamado"])


class OperationsAnalyticsTests(unittest.TestCase):
    def test_booking_events_can_overlap_but_outcomes_are_exclusive(self):
        frame = pd.DataFrame({
            "tipo": ["Agendamentos"] * 3,
            "situacao": ["Finalizado", "Cancelado", "Confirmado"],
            "data_operacional": pd.to_datetime(["2026-12-01 10:00", "2026-12-01 09:00", "2026-12-01 11:00"]),
            "reserva_confirmada_em": ["2026-11-29 10:00", "", "2026-11-29 14:00"],
            "finalizado_em": ["2026-12-01 11:00", "", ""],
            "reservado_em": ["2026-12-01 09:00", "2026-12-02 09:00", ""],
            "tempo_de_espera_hh_mm": ["00:15", "", ""],
            "duracao_min": [45.0, None, None],
        })
        results = operation_outcomes(frame).iloc[0]
        self.assertEqual(results[["Registros", "Concluídos", "Cancelados"]].tolist(), [3, 1, 1])
        self.assertEqual(booking_events(frame)["Registros"].tolist(), [2, 1])
        times = booking_times(frame)
        self.assertEqual(times["Registros"].tolist(), [1, 1, 1])
        self.assertEqual(times["Mediana"].tolist(), [1, 15, 45])

    def test_recorded_values_and_incomplete_start_times(self):
        amounts = recorded_values(pd.Series(["R$ 1.234,50", "0", "", "—", "100,25", "SEM VALOR"]))
        self.assertEqual(amounts.count(), 3)
        self.assertEqual(amounts.sum(), 1334.75)
        base = pd.DataFrame({"inicio": ["09:31", "10:22:30", "25:00", "—"], "data_operacional": pd.Timestamp("2026-12-01")})
        started = operation_start(base)
        self.assertEqual(started.dropna().dt.strftime("%H:%M:%S").tolist(), ["09:31:00", "10:22:30"])

    def test_search_treats_special_characters_as_literal(self):
        records = pd.DataFrame({"cliente": ["Grupo [A]", "Grupo B"], "senha": ["S01", "S02"]})
        self.assertEqual(find_records(records, "[a]", ("cliente", "senha")).index.tolist(), [0])


if __name__ == "__main__":
    unittest.main()
