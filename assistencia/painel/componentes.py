"""Componentes visuais compartilhados no painel."""

from collections import Counter
from html import escape

import pandas as pd
import plotly.express as px
import streamlit as st

from assistencia.relatorios import filter_options


LIGHT_BLUE = "#1896D8"
PINK = "#CC1B63"
PURPLE = "#7565AD"
TEAL = "#299F94"
COLORS = [LIGHT_BLUE, PINK, PURPLE, TEAL]
LABELS = {
    "data_operacional": "Data e hora", "tipo": "Tipo", "empresa": "Empresa", "situacao": "Status",
    "responsavel_operacional": "Responsável", "plano_operacional": "Plano", "duracao_min": "Duração (min)",
    "cliente": "Cliente", "uf": "UF", "cidade": "Cidade", "modalidade": "Modalidade", "agenda": "Agenda",
    "tipo_de_instalacao": "Tipo de instalação", "status": "Status", "responsavel": "Responsável", "origem": "Origem",
    "catalogo": "Catálogo", "area": "Área", "item": "Item", "departamento": "Departamento", "ticket_id": "ID do ticket",
    "chat_id": "ID do chat", "sla_atendimento": "SLA de atendimento", "sla_solucao": "SLA de solução",
    "tipo_de_atendimento": "Tipo de atendimento", "sistema": "Sistema", "contratual": "Contratual",
    "estagio": "Estágio", "categoria_fonte": "Origem da classificação", "reserva_confirmada_em": "Confirmação",
    "vencimento_solucao_em": "Prazo de solução", "vencimento_atendimento_em": "Prazo de atendimento",
    "aberto_em": "Abertura", "fechado_em": "Fechamento", "primeiro_atendimento_em": "Primeiro atendimento",
    "tempo_de_espera_hh_mm": "Tempo de espera", "valor_da_instalacao": "Valor da instalação",
    "agendado_com": "Agendado com", "origem_registro": "Origem do registro", "referencia_em": "Referência dos dados",
    "descricao_resumida": "Descrição resumida", "razao_social": "Razão social", "valor_cobrado": "Valor cobrado",
}


def number(value):
    return f"{value:,.0f}".replace(",", ".")


def kpi_card(label, value, detail=""):
    st.markdown(
        f"""
        <div style="border:1px solid rgba(128,128,128,.22); border-radius:12px;
                    padding:14px 16px; min-height:110px; background:rgba(128,128,128,.045);">
          <div style="font-size:.85rem; opacity:.82;">{escape(label)}</div>
          <div style="font-size:clamp(1.35rem,2.7vw,2rem); font-weight:800; color:{LIGHT_BLUE};">{escape(value)}</div>
          <div style="font-size:.78rem; opacity:.72;">{escape(detail)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def cards(items):
    for column, (label, value, detail) in zip(st.columns(len(items)), items):
        with column:
            kpi_card(label, value, detail)


def show_period(bounds):
    if bounds:
        st.caption(f"Período de {bounds[0]:%d/%m/%Y} a {bounds[1]:%d/%m/%Y}")


def multiselects(frame, fields, prefix):
    return {name: st.multiselect(LABELS.get(name, name), filter_options(frame, name), key=f"{prefix}_{name}")
            for name in fields if name in frame.columns and frame[name].astype("string").str.strip().replace("", pd.NA).notna().any()}


def trend(frame, *, group="tipo"):
    dated = frame.dropna(subset=["data_operacional"])
    if dated.empty:
        st.info("Sem datas disponíveis para exibir a evolução.")
        return
    monthly = (
        dated.assign(mes=dated["data_operacional"].dt.to_period("M").dt.to_timestamp())
        .groupby(["mes", group], as_index=False).size()
        .rename(columns={"mes": "Mês", group: "Tipo", "size": "Registros"})
    )
    fig = px.line(monthly, x="Mês", y="Registros", color="Tipo", markers=True, color_discrete_sequence=COLORS)
    fig.update_layout(height=320, margin=dict(l=4, r=8, t=8, b=4), legend=dict(orientation="h", y=-0.25))
    st.plotly_chart(fig, width="stretch")


def status_chart(frame):
    counts = frame.assign(situacao=frame["situacao"].astype("string").replace("", pd.NA).fillna("Não informado"))
    counts = counts.groupby(["tipo", "situacao"], as_index=False).size().rename(
        columns={"tipo": "Tipo", "situacao": "Status", "size": "Registros"}
    )
    fig = px.bar(counts, x="Registros", y="Tipo", color="Status", orientation="h", color_discrete_sequence=COLORS)
    fig.update_layout(height=320, margin=dict(l=4, r=8, t=8, b=4), legend=dict(orientation="h", y=-0.27))
    st.plotly_chart(fig, width="stretch")


def detail_table(frame, defaults, key):
    helper_fields = {"linha_origem", "registro_id", "origem_registro", "tipo_registro"}
    columns = [col for col in frame.columns if col not in helper_fields and (
        col in defaults or frame[col].astype("string").str.strip().replace("", pd.NA).notna().any()
    )]
    selected = st.multiselect(
        "Colunas da tabela", columns, default=[name for name in defaults if name in columns],
        format_func=lambda name: LABELS.get(name, name.replace("_", " ").capitalize()), key=f"{key}_columns",
    )
    if not selected:
        st.info("Selecione as colunas que deseja consultar.")
        return
    display = frame.sort_values("data_operacional", ascending=False)[selected].copy()
    labels = [LABELS.get(name, name.replace("_", " ").capitalize()) for name in selected]
    count = Counter(labels)
    display.columns = [f"{label} ({name})" if count[label] > 1 else label for label, name in zip(labels, selected)]
    # A planilha CSV pode ser aberta fora do painel.
    csv = display.map(lambda v: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v)
    st.dataframe(display, width="stretch", hide_index=True, height=390)
    st.download_button("Baixar dados filtrados", csv.to_csv(index=False, sep=";").encode("utf-8-sig"),
                       file_name=f"{key}.csv", mime="text/csv", key=f"{key}_download")
