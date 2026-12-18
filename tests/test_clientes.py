import unittest

import pandas as pd

from assistencia.clientes import CustomerVolume, customer_rankings


class CustomerRankingsTests(unittest.TestCase):
    def test_ticket_ranking_includes_closed_cases_and_uses_its_own_limit(self):
        tickets = pd.DataFrame({
            "cliente": ["Azul", "Verde", "Verde", "Verde"],
            "status": ["ABERTO", "FECHADO", "FECHADO", "ABERTO"],
        })
        chats = pd.DataFrame({"cliente": ["Azul"] * 4 + ["Rosa"] * 6})
        by_total, by_ticket, missing = customer_rankings(tickets, chats, limit=2)
        self.assertEqual(by_total, [CustomerVolume("Rosa", 6, 0, 0), CustomerVolume("Azul", 4, 1, 1)])
        self.assertEqual(by_total[1].total, 5)
        self.assertEqual(by_ticket, [CustomerVolume("Verde", 0, 3, 1), CustomerVolume("Azul", 4, 1, 1)])
        self.assertEqual(missing, 0)

    def test_case_and_whitespace_merge_but_accents_and_punctuation_remain_distinct(self):
        tickets = pd.DataFrame({"cliente": ["  Café   Sul ", "Cafe Sul"], "status": ["ABERTO", "FECHADO"]})
        chats = pd.DataFrame({"cliente": ["café\tSul", "Café-Sul"]})
        by_total, by_ticket, missing = customer_rankings(tickets, chats)
        self.assertEqual(by_total[0], CustomerVolume("Café Sul", 1, 1, 1))
        self.assertEqual({row.name for row in by_total}, {"Café Sul", "Cafe Sul", "Café-Sul"})
        self.assertEqual([row.name for row in by_ticket], ["Cafe Sul", "Café Sul"])
        self.assertEqual(missing, 0)

    def test_ties_are_alphabetical_and_stable_with_default_limit(self):
        tickets = pd.DataFrame({"cliente": list("FEDCBA"), "status": "FECHADO"})
        for frame in (tickets, tickets.iloc[::-1]):
            by_total, by_ticket, _ = customer_rankings(frame, pd.DataFrame())
            self.assertEqual([row.name for row in by_total], list("ABCDE"))
            self.assertEqual(by_ticket, by_total)

    def test_unknown_customers_are_counted_separately_on_both_channels(self):
        tickets = pd.DataFrame({"cliente": ["-", "  ", "NÃO   informado", None], "status": "ABERTO"})
        chats = pd.DataFrame({"cliente": [pd.NA, "N/A", "Nao informado", "Laranja"]})
        result = customer_rankings(tickets, chats)
        self.assertEqual(result, ([CustomerVolume("Laranja", 1, 0, 0)], [], 7))

    def test_empty_period(self):
        self.assertEqual(customer_rankings(pd.DataFrame(), pd.DataFrame()), ([], [], 0))
