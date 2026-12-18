import unittest

import pandas as pd

from assistencia.indicadores import Average, channels_by_type, services_by_type, support_channels
from assistencia.painel.resumo import _customers, _presentation


class PresentationTests(unittest.TestCase):
    def setUp(self):
        start = pd.Timestamp("2026-03-01 09:00")
        self.tickets = pd.DataFrame({
            "status": ["FECHADO", "ABERTO", "FECHADO"],
            "cliente": ["Alfa", "Beta", "Gama"],
            "natureza": ["Dúvida", "Dúvida", "Incidente"],
            "aberto_em": start,
            "primeiro_atendimento_em": start + pd.to_timedelta([10, 20, -1], unit="min"),
            "fechado_em": start + pd.to_timedelta([60, None, 120], unit="min"),
            "avaliacao_nota": [4, None, 3],
        })
        self.chats = pd.DataFrame({
            "status": ["FECHADO", "CANCELADO", "FECHADO"],
            "cliente": ["Alfa", "Beta", "Loja <Sul>"],
            "item": ["Conexão", "Conexão", "-"],
            "iniciado_em": start,
            "assumido_em": start + pd.to_timedelta([1, None, 4], unit="min"),
            "primeira_mensagem_em": start + pd.to_timedelta([3, None, None], unit="min"),
            "finalizado_em": start + pd.to_timedelta([9, 1, -5], unit="min"),
            "avaliacao_nota": [5, None, None],
        })
        self.services = pd.DataFrame({
            "tipo": ["Instalações"] * 5 + ["Atendimentos técnicos"],
            "modalidade": ["Híbrida", " hibrida ", "Presencial", "Remoto", None, "Presencial"],
            "situacao": ["Concluído", "Cancelado", "Finalizado", "Concluído", "Reagendar", "Concluído"],
            "duracao_min": [30, 120, 60, None, None, 95],
        })

    def test_channel_averages_use_valid_times_per_record(self):
        chat, ticket, overall = support_channels(self.tickets, self.chats)
        self.assertEqual(chat.response, Average(3, 1))
        self.assertEqual(chat.resolution, Average(9, 1))
        self.assertEqual(ticket.response, Average(15, 2))
        self.assertEqual(ticket.resolution, Average(90, 2))
        self.assertEqual((overall.total, overall.closed), (6, 4))
        self.assertEqual(overall.rating, Average(4, 3))
        self.assertEqual(overall.response, Average(11, 3))
        self.assertEqual(overall.resolution, Average(63, 3))

    def test_empty_channel_does_not_affect_other_channel(self):
        chat, ticket, overall = support_channels(self.tickets, self.chats.iloc[:0])
        self.assertEqual(chat.response, Average(None, 0))
        self.assertEqual(overall.response, ticket.response)
        self.assertEqual(overall.resolution, ticket.resolution)

    def test_category_and_nature_use_distinct_fields_and_keep_missing_labels(self):
        chats = channels_by_type(self.chats, chat=True)
        self.assertEqual([(row.label, row.total) for row in chats], [("Conexão", 2), ("Sem classificação", 1)])
        tickets = channels_by_type(self.tickets, chat=False)
        self.assertEqual([row.label for row in tickets], ["Dúvida", "Incidente"])
        self.assertEqual(tickets[0].resolution, Average(60, 1))
        compact = channels_by_type(self.tickets, chat=False, limit=1)
        self.assertEqual(compact[1].label, "Demais tipos")
        self.assertEqual(sum(row.total for row in compact), len(self.tickets))

    def test_modalities_and_totals_are_scoped_to_their_service(self):
        groups = services_by_type(self.services.iloc[:5], "modalidade")
        modes = {group.label: group for group in groups}
        self.assertEqual(modes["Híbrida"].total, 2)
        self.assertEqual(modes["Híbrida"].duration, Average(30, 1))
        self.assertEqual(modes["Presencial"].duration, Average(60, 1))
        self.assertEqual(modes["Remota"].duration, Average(None, 0))
        self.assertEqual(modes["Sem classificação"].completed, 0)
        html = _presentation(None, self.services, self.tickets, self.chats)
        self.assertIn("1 h 35 min", html)
        self.assertIn("11 min (3)", html)
        self.assertIn("1 h 03 min (3)", html)
        self.assertIn("Loja &lt;Sul&gt;", _customers(self.tickets, self.chats))
