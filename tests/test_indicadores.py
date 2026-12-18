import unittest
from datetime import date

import pandas as pd

from assistencia.dados.tiflux import CHAT_COLUMNS, TICKET_COLUMNS
from assistencia.indicadores import Average, Ratio, summarize, volume_over_time
from assistencia.painel.resumo import _highlights
from assistencia.relatorios import between, prepare_support, sla


class SummaryTests(unittest.TestCase):
    def setUp(self):
        start = pd.Timestamp("2026-03-01 09:00")
        self.tickets = pd.DataFrame({
            "status": ["FECHADO", "FECHADO", "ABERTO", "ABERTO"],
            "avaliacao_nota": [5, 4, 6, 0],
            "sla_atendimento": ["SIM", "NAO", "EM_ANDAMENTO", None],
            "sla_solucao": ["SIM", "SIM", "NAO", "EM_ANDAMENTO"],
            "aberto_em": start,
            "primeiro_atendimento_em": start + pd.to_timedelta([10, 20, -1, None], unit="min"),
            "fechado_em": start + pd.to_timedelta([30, 90, None, None], unit="min"),
            "referencia_em": pd.Timestamp("2026-03-01 12:00"),
            "vencimento_atendimento_em": pd.Timestamp("2026-03-01 10:00"),
            "vencimento_estagio_em": pd.NaT,
            "vencimento_solucao_em": start + pd.to_timedelta([1, 1, 2, 4], unit="h"),
        })
        self.chats = pd.DataFrame({
            "status": ["FECHADO", "FECHADO", "CANCELADO"],
            "avaliacao_nota": [1, None, None],
            "assumido_em": [start, start, pd.NaT],
            "espera_util_min": [0, 6, 90],
            "duracao_util_min": [-1, 20, 90],
        })
        self.operations = pd.DataFrame({
            "tipo": ["Agendamentos"] * 3 + ["Instalações"] * 2 + ["Atendimentos técnicos"],
            "situacao": ["Finalizado", "Cancelado", "Não compareceu", "Concluído", "Reagendar", "Concluído"],
            "duracao_min": [20, 80, 80, 45, 90, None],
        })

    def test_overall_rating_uses_each_valid_response_once(self):
        ratings = summarize(self.operations, self.tickets, self.chats).ratings
        self.assertEqual(ratings["Chamados"], Average(4.5, 2))
        self.assertEqual(ratings["Chats"], Average(1, 1))
        self.assertEqual(ratings["Geral"].count, 3)
        self.assertAlmostEqual(ratings["Geral"].value, 10 / 3)

    def test_times_exclude_invalid_values_and_ineligible_records_but_keep_zero(self):
        times = summarize(self.operations, self.tickets, self.chats).times
        self.assertEqual(times["1º atendimento"], Average(15, 2))
        self.assertEqual(times["Fechamento"], Average(60, 2))
        self.assertEqual(times["Espera no chat"], Average(3, 2))
        self.assertEqual(times["Duração do chat"], Average(20, 1))
        self.assertEqual(times["Agendamentos"], Average(20, 1))
        self.assertEqual(times["Instalações"], Average(45, 1))
        self.assertEqual(times["Atendimentos técnicos"], Average(None, 0))

    def test_volumes_and_outcomes_have_distinct_denominators(self):
        summary = summarize(self.operations, self.tickets, self.chats)
        self.assertEqual(summary.total, 13)
        self.assertEqual(summary.volumes, {
            "Chamados": 4, "Chats": 3, "Agendamentos": 3, "Instalações": 2, "Atendimentos técnicos": 1,
        })
        self.assertEqual(summary.rates["Atendimento no prazo"], Ratio(1, 2))
        self.assertEqual(summary.rates["Solução no prazo"], Ratio(2, 3))
        self.assertAlmostEqual(summary.rates["Solução no prazo"].percent, 200 / 3)
        self.assertEqual(summary.rates["Chamados fechados"], Ratio(2, 4))
        self.assertEqual(summary.rates["Chats assumidos"], Ratio(2, 3))
        self.assertEqual(summary.rates["Operações concluídas"], Ratio(3, 6))
        self.assertEqual(summary.attention, {
            "Chamados em aberto": 2, "Com solução vencida": 1, "Chats cancelados": 1,
            "Cancelamentos e faltas na operação": 2, "Operações a reagendar": 1,
        })

    def test_unknown_deadlines_are_distinct_from_zero_overdue_tickets(self):
        self.tickets["referencia_em"] = pd.NaT
        summary = summarize(self.operations, self.tickets, self.chats)
        self.assertIsNone(summary.attention["Com solução vencida"])

    def test_time_difference_matches_the_displayed_averages(self):
        current = summarize(self.operations, self.tickets, self.chats)
        previous = summarize(self.operations, self.tickets, self.chats)
        current.times["1º atendimento"] = Average(14.4, 35)
        previous.times["1º atendimento"] = Average(16.6, 30)
        html = _highlights(current, previous)
        for value in ("14 min", "17 min", "−3 min"):
            self.assertIn(value, html)

    def test_sheet_dates_include_last_night_and_accented_sla_counts_as_missed(self):
        columns = list(dict.fromkeys(["tipo_registro", *TICKET_COLUMNS, *CHAT_COLUMNS]))
        rows = [
            {"tipo_registro": "ticket", "aberto_em": stamp, "sla_solucao": result}
            for stamp, result in [
                ("01/03/2026 00:00", "SIM"), ("15/03/2026 23:59", " não "),
                ("16/03/2026 00:00", "NAO"), (None, "NAO"),
            ]
        ]
        tickets, _ = prepare_support(pd.DataFrame(rows, columns=columns))
        first_half = between(tickets, (date(2026, 3, 1), date(2026, 3, 15)))
        self.assertEqual(sla(first_half, "sla_solucao"), (1, 2))

    def test_empty_period_has_zero_counts_and_no_averages_or_percentages(self):
        summary = summarize(self.operations.iloc[:0], self.tickets.iloc[:0], self.chats.iloc[:0])
        self.assertEqual(summary.total, 0)
        self.assertEqual(summary.attention["Com solução vencida"], 0)
        for average in [*summary.times.values(), *summary.ratings.values()]:
            self.assertEqual(average, Average(None, 0))
        for rate in summary.rates.values():
            self.assertIsNone(rate.percent)


class VolumeTests(unittest.TestCase):
    def test_daily_counts_include_quiet_days_and_both_period_boundaries(self):
        bounds = date(2026, 3, 1), date(2026, 3, 5)
        tickets = pd.DataFrame({"data_operacional": pd.to_datetime(["2026-03-02 08:10", "2026-03-04 23:59"])})
        chats = pd.DataFrame({"data_operacional": pd.to_datetime(["2026-03-02 09:20"])})
        operations = pd.DataFrame({"data_operacional": pd.to_datetime(["2026-03-04 10:00"])})
        counts, frequency = volume_over_time(operations, tickets, chats, bounds)
        self.assertEqual(frequency, "D")
        self.assertEqual(list(counts.index), list(pd.date_range(*bounds)))
        self.assertEqual(counts["Chats"].tolist(), [0, 1, 0, 0, 0])
        self.assertEqual(counts["Tickets"].tolist(), [0, 1, 0, 1, 0])
        self.assertEqual(counts["Operações"].tolist(), [0, 0, 0, 1, 0])

    def test_no_activity_and_no_bounds_produces_no_timeline(self):
        empty = pd.DataFrame({"data_operacional": pd.to_datetime([])})
        counts, frequency = volume_over_time(empty, empty, empty, None)
        self.assertTrue(counts.empty)
        self.assertIsNone(frequency)
