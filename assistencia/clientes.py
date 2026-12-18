"""Volume de suporte por cliente no período selecionado."""

from dataclasses import dataclass

import pandas as pd

from assistencia.analises import clean_text


@dataclass(frozen=True)
class CustomerVolume:
    name: str
    chats: int
    tickets: int
    open_tickets: int

    @property
    def total(self):
        return self.chats + self.tickets


def customer_rankings(tickets, chats, limit=5):
    """Conta cada registro no seu canal, inclusive chats vinculados a chamados."""
    records = pd.concat([
        tickets.reindex(columns=["cliente", "status"]).assign(ticket=1),
        chats.reindex(columns=["cliente"]).assign(ticket=0),
    ], ignore_index=True)
    records["name"] = clean_text(records["cliente"]).str.replace(r"\s+", " ", regex=True)
    records["open"] = records["status"].eq("ABERTO").fillna(False)
    keys = records["name"].str.casefold()
    keys = keys.mask(keys.isin(["não informado", "nao informado"]))

    # A ordem alfabética dos grupos desempata os dois rankings. A grafia
    # exibida também é estável quando muda a ordem das linhas na planilha.
    counts = records.groupby(keys, sort=True).agg(
        name=("name", "min"),
        total=("name", "size"),
        tickets=("ticket", "sum"),
        open_tickets=("open", "sum"),
    )

    def ranking(column):
        top = counts.loc[counts[column] > 0].nlargest(limit, column)
        return [
            CustomerVolume(row.name, row.total - row.tickets, row.tickets, int(row.open_tickets))
            for row in top.itertuples(index=False)
        ]

    return ranking("total"), ranking("tickets"), int(keys.isna().sum())
