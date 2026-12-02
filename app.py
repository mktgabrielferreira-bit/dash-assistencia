"""Painel Streamlit de assistência, alimentado por importações."""

from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from hmac import compare_digest
from html import escape
import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import gspread
from google.oauth2.service_account import Credentials
from openpyxl import load_workbook
import pandas as pd
import plotly.express as px
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from importacao import import_file
from relatorios import OPERATION_TYPES, between, filter_options, filter_values, prepare_operations, prepare_support, sla
from schema import IMPORT_COLUMNS, IMPORTS_SHEET, NEXTQS_SOURCE, OPERATIONS_SHEET, SUPPORT_SHEET, TIFLUX_SOURCE


LIGHT_BLUE = "#1896D8"
PINK = "#CC1B63"
PURPLE = "#7565AD"
TEAL = "#299F94"
COLORS = [LIGHT_BLUE, PINK, PURPLE, TEAL]
LOGO_PATH = Path(__file__).resolve().parent / "assets" / "nextqs_logo.png"
PAGES = ("RESUMO", "SUPORTE", "AGENDAMENTOS", "CADASTRAR")
LABELS = {
    "data_operacional": "Data e hora", "tipo": "Tipo", "empresa": "Empresa", "situacao": "Status",
    "responsavel_operacional": "Responsável", "plano_operacional": "Plano", "duracao_min": "Duração (min)",
    "cliente": "Cliente", "uf": "UF", "cidade": "Cidade", "modalidade": "Modalidade", "agenda": "Agenda",
    "tipo_de_instalacao": "Tipo de instalação", "status": "Status", "responsavel": "Responsável", "origem": "Origem",
    "catalogo": "Catálogo", "area": "Área", "item": "Item", "departamento": "Departamento", "ticket_id": "ID do ticket",
    "chat_id": "ID do chat", "sla_atendimento": "SLA de atendimento", "sla_solucao": "SLA de solução",
    "tipo_de_atendimento": "Tipo de atendimento", "sistema": "Sistema", "contratual": "Contratual",
}


def require_password(secrets):
    try:
        expected = secrets.get("app_password") or secrets.get("SENHA_DASH")
    except StreamlitSecretNotFoundError:
        expected = None
    if not expected or st.session_state.get("authenticated"):
        return
    st.title("Acesso restrito")
    _, middle, _ = st.columns([1, 2, 1])
    with middle, st.form("login"):
        password = st.text_input("Senha de acesso", type="password")
        if st.form_submit_button("Entrar", width="stretch"):
            if compare_digest(password.encode(), str(expected).encode()):
                st.session_state.authenticated = True
                st.rerun()
            st.error("Senha incorreta.")
    st.stop()


def open_spreadsheet(spreadsheet_id, *, write=False):
    scope = "https://www.googleapis.com/auth/spreadsheets"
    creds = Credentials.from_service_account_info(
        dict(st.secrets["google_service_account"]),
        scopes=[scope if write else scope + ".readonly"],
    )
    return gspread.authorize(creds).open_by_key(spreadsheet_id)


@st.cache_data(ttl=300, show_spinner=False)
def read_tables(spreadsheet_id, workbook_path, names):
    if workbook_path:
        with closing(load_workbook(workbook_path, read_only=True, data_only=True)) as workbook:
            return {name: to_frame(workbook[name].values, name) for name in names}
    spreadsheet = open_spreadsheet(spreadsheet_id)
    return {name: to_frame(spreadsheet.worksheet(name).get_all_values(), name) for name in names}


def to_frame(values, name):
    values = iter(values)
    headers = list(next(values, []))
    while headers and headers[-1] in ("", None):
        headers.pop()
    if not headers or len(set(headers)) != len(headers) or any(not isinstance(field, str) or not field for field in headers):
        raise ValueError(f"O cabeçalho da aba {name} é inválido.")
    data = []
    for row in values:
        if len(row) > len(headers) and any(value not in ("", None) for value in row[len(headers):]):
            raise ValueError(f"A aba {name} possui dados sem cabeçalho.")
        padded = list(row[:len(headers)]) + [None] * max(0, len(headers) - len(row))
        if any(value not in ("", None) for value in padded):
            data.append(padded)
    return pd.DataFrame(data, columns=headers)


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


def filters_period(today, frames):
    with st.sidebar:
        st.subheader("Filtros")
        options = ("Este ano", "Este mês", "Últimos 30 dias", "Todo o período", "Personalizado")
        preset = st.selectbox("Período", options, key="global_period")
        match preset:
            case "Este ano":
                end_previous = (pd.Timestamp(today) - pd.DateOffset(years=1)).date()
                return (date(today.year, 1, 1), today), (date(today.year - 1, 1, 1), end_previous)
            case "Este mês":
                start = today.replace(day=1)
                end_previous_month = start - timedelta(days=1)
                prior_start = end_previous_month.replace(day=1)
                prior_end = min(end_previous_month, prior_start + (today - start))
                return (start, today), (prior_start, prior_end)
            case "Últimos 30 dias":
                start = today - timedelta(days=29)
                return (start, today), (start - timedelta(days=30), start - timedelta(days=1))
            case "Personalizado":
                all_dates = pd.concat([frame["data_operacional"] for frame in frames]).dropna()
                start = all_dates.min().date() if not all_dates.empty else today
                end = all_dates.max().date() if not all_dates.empty else today
                selection = st.date_input("Intervalo", value=(start, end), format="DD/MM/YYYY", key="global_range")
                if len(selection) != 2:
                    st.info("Selecione as duas datas para aplicar o período.")
                    st.stop()
                start, end = selection
                return (start, end), (start - (end - start) - timedelta(days=1), start - timedelta(days=1))
    return None, None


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


def render_summary(operations, tickets, bounds, previous_bounds):
    st.title("Resumo")
    show_period(bounds)
    current = between(operations, bounds)
    current_tickets = between(tickets, bounds)
    previous = between(operations, previous_bounds) if previous_bounds else None
    previous_tickets = between(tickets, previous_bounds) if previous_bounds else None
    if previous_bounds and (not previous.empty or not previous_tickets.empty):
        st.caption(f"Comparação com {previous_bounds[0]:%d/%m/%Y} a {previous_bounds[1]:%d/%m/%Y}.")
    previous_counts = previous["tipo"].value_counts().to_dict() if previous is not None else {}
    items = [("Chamados de suporte", len(current_tickets), len(previous_tickets) if previous_tickets is not None and not previous_tickets.empty else None)]
    for label in OPERATION_TYPES.values():
        items.append((label, int(current["tipo"].eq(label).sum()), previous_counts.get(label)))
    cards([(label, number(count), f"{count - prior:+,}".replace(",", ".") + " ante o período anterior" if prior is not None else "")
           for label, count, prior in items])
    combined = pd.concat([
        current[["data_operacional", "tipo", "situacao"]],
        current_tickets[["data_operacional", "status"]].rename(columns={"status": "situacao"}).assign(tipo="Chamados de suporte"),
    ], ignore_index=True)
    if combined.empty:
        st.info("Nenhum registro no período selecionado.")
        return
    left, right = st.columns(2)
    with left:
        st.subheader("Evolução mensal")
        trend(combined)
    with right:
        st.subheader("Distribuição por status")
        status_chart(combined)


def render_support(tickets, chats, bounds):
    st.title("Suporte")
    show_period(bounds)
    with st.sidebar.expander("Filtros de suporte"):
        date_field = st.selectbox("Data dos chamados", ("Abertura", "Fechamento"), key="support_date")
        linked = st.checkbox("Somente chats vinculados aos chamados filtrados", key="support_linked")
        common = ["cliente", "responsavel", "origem", "catalogo", "area", "item"]
        common_data = pd.concat([tickets[common].astype("string"), chats[common].astype("string")], ignore_index=True)
        shared = multiselects(common_data, common, "support")
        ticket_filters = multiselects(tickets, ("status", "natureza", "causa", "sla_atendimento", "sla_solucao"), "ticket")
        chat_filters = multiselects(chats, ("status", "departamento"), "chat")
    if date_field == "Fechamento":
        tickets = tickets.loc[tickets["status"].eq("FECHADO") & tickets["fechado_em"].notna()].assign(
            data_operacional=lambda df: df["fechado_em"]
        )
    tickets = filter_values(between(tickets, bounds), {**shared, **ticket_filters})
    chats = filter_values(between(chats, bounds), {**shared, **chat_filters})
    if linked:
        chats = chats.loc[chats["ticket_id"].astype("string").isin(tickets["ticket_id"].astype("string"))]

    def sla_card(label, field):
        met, assessed = sla(tickets, field)
        rate = f"{100 * met / assessed:.1f}%".replace(".", ",") if assessed else "—"
        return label, rate, f"{number(met)} de {number(assessed)} avaliados"

    cards([
        ("Chamados", number(len(tickets)), f"{number(tickets['status'].eq('ABERTO').sum())} em aberto"),
        ("Chats", number(len(chats)), f"{number(chats['status'].eq('CANCELADO').sum())} cancelados"),
        sla_card("SLA de atendimento", "sla_atendimento"),
        sla_card("SLA de solução", "sla_solucao"),
    ])
    if tickets.empty and chats.empty:
        st.info("Nenhum chamado ou chat nos filtros selecionados.")
        return
    combined = pd.concat([
        tickets[["data_operacional", "status"]].assign(tipo="Chamados"),
        chats[["data_operacional", "status"]].assign(tipo="Chats"),
    ], ignore_index=True).rename(columns={"status": "situacao"})
    left, right = st.columns(2)
    with left:
        st.subheader("Evolução mensal")
        trend(combined)
    with right:
        st.subheader("Distribuição por status")
        status_chart(combined)

    with st.expander("Qualidade do atendimento"):
        closed = tickets.loc[tickets["status"].eq("FECHADO")]
        attended = chats.loc[chats["status"].eq("FECHADO") & chats["assumido_em"].notna()]
        averages = [
            ("Duração útil dos chamados fechados (min)", closed["duracao_util_min"]),
            ("Espera dos chats atendidos (min)", attended["espera_util_min"]),
            ("Avaliação dos chamados (1–5)", tickets["avaliacao_nota"]),
            ("Avaliação dos chats (1–5)", chats["avaliacao_nota"]),
        ]
        quality = pd.DataFrame([
            {"Indicador": label, "Média": series.mean(), "Registros avaliados": int(series.notna().sum())}
            for label, series in averages
        ])
        st.dataframe(quality, width="stretch", hide_index=True, column_config={
            "Média": st.column_config.NumberColumn(format="%.1f")
        })
        st.caption("O SLA considera apenas os resultados SIM e NÃO.")

    st.subheader("Detalhamento")
    view = st.selectbox("Tipo de registro", ("Chamados", "Chats"), key="support_detail")
    frame = tickets if view == "Chamados" else chats
    if frame.empty:
        st.info("Nenhum registro deste tipo nos filtros selecionados.")
        return
    default_columns = ("data_operacional", "ticket_id", "cliente", "status", "responsavel", "sla_atendimento", "sla_solucao")
    if view == "Chats":
        default_columns = ("data_operacional", "chat_id", "ticket_id", "cliente", "status", "responsavel", "departamento")
    detail_table(frame, default_columns, "chamados" if view == "Chamados" else "chats")


def render_operations(operations, bounds):
    st.title("Agendamentos")
    show_period(bounds)
    current = between(operations, bounds)
    with st.sidebar.expander("Filtros de agendamentos", expanded=True):
        selection = multiselects(current, ("tipo", "empresa", "situacao", "responsavel_operacional",
                                          "modalidade", "agenda", "tipo_de_instalacao", "tipo_de_atendimento",
                                          "plano_operacional", "sistema", "uf", "cidade"), "operations")
    current = filter_values(current, selection)
    if current.empty:
        st.info("Nenhum registro operacional nos filtros selecionados.")
        return
    completed = current.loc[current["situacao"].isin(["Finalizado", "Concluído"])]
    cards([
        ("Registros operacionais", number(len(current)), ""),
        ("Concluídos ou finalizados", number(len(completed)), f"{100 * len(completed) / len(current):.1f}% do total".replace(".", ",")),
        ("Cancelados ou ausentes", number(current["situacao"].isin(["Cancelado", "Não compareceu"]).sum()), ""),
    ])
    left, right = st.columns(2)
    with left:
        st.subheader("Evolução mensal")
        trend(current)
    with right:
        st.subheader("Distribuição por status")
        status_chart(current)
    st.subheader("Registros filtrados")
    detail_table(current, ("data_operacional", "tipo", "empresa", "cliente", "situacao",
                           "responsavel_operacional", "uf", "duracao_min"), "agendamentos")


def render_imports(logs, spreadsheet_id, local_mode):
    st.title("Cadastrar")
    flash = st.session_state.pop("import_result", None)
    if flash:
        source, result = flash
        st.success(f"Dados {source} importados. {number(result.inseridos)} inseridos, "
                   f"{number(result.atualizados)} atualizados, {number(result.ignorados)} ignorados e "
                   f"{number(result.rejeitados)} rejeitados.")
        for warning in result.avisos:
            st.warning(warning)
    if local_mode:
        st.info("Prévia local da planilha. Configure a base no Google Sheets para importar arquivos.")
    for column, (source, suffix, caption) in zip(st.columns(2), (
        (TIFLUX_SOURCE, "xlsx", "Exportação com as abas Tickets e Chats."),
        (NEXTQS_SOURCE, "csv", "Relatório Detalhado de Atendimento no modelo NextQS."),
    )):
        with column, st.container(border=True):
            st.subheader(f"Dados {source}")
            st.caption(caption)
            last = logs.loc[logs["fonte"].eq(source)]
            if last.empty:
                st.caption("Nenhuma importação registrada.")
            else:
                event = last.iloc[-1]
                st.caption(f"Última importação em {event['importado_em']}. Arquivo {event['arquivo']}.")
                st.caption(f"{event['inseridos']} inseridos, {event['atualizados']} atualizados e {event['ignorados']} ignorados.")
            file = st.file_uploader(f"Selecionar arquivo de {source}", type=[suffix], key=f"file_{source}", disabled=local_mode)
            if not st.button(f"Importar dados {source}", key=f"submit_{source}", type="primary",
                             width="stretch", disabled=file is None or local_mode):
                continue
            try:
                with st.spinner("Validando o arquivo e atualizando a base..."):
                    result = import_file(open_spreadsheet(spreadsheet_id, write=True), source, file.name, file.getvalue())
            except ValueError as exc:
                rejected = getattr(exc, "rejected", None)
                total = f"{number(rejected)} registros rejeitados." if rejected is not None else "Arquivo rejeitado."
                st.error(f"{total} Nenhum registro foi gravado.")
                st.text(str(exc))
            except Exception:
                logging.exception("Falha na importação de %s", source)
                st.error("Não foi possível confirmar a importação. Verifique a última importação antes de reenviar.")
            else:
                read_tables.clear()
                st.session_state.import_result = (source, result)
                st.rerun()


def main():
    st.set_page_config(page_title="Dashboard de Assistência", layout="wide")
    secrets = st.secrets
    require_password(secrets)
    local_path = os.environ.get("ASSISTENCIA_XLSX", "")
    try:
        spreadsheet_id = secrets.get("spreadsheet_id", "")
    except StreamlitSecretNotFoundError:
        spreadsheet_id = ""
    if not local_path and not spreadsheet_id:
        st.error("Configure o spreadsheet_id da base migrada nos secrets.")
        return

    st.session_state.setdefault("section", PAGES[0])
    with st.sidebar:
        if LOGO_PATH.exists():
            st.image(str(LOGO_PATH), width="stretch")
        for page in PAGES:
            st.button(page, width="stretch", type="primary" if page == st.session_state.section else "secondary",
                      on_click=lambda name=page: st.session_state.update(section=name), key=f"nav_{page}")
        st.divider()

    section = st.session_state.section
    names = {
        "RESUMO": (OPERATIONS_SHEET, SUPPORT_SHEET), "SUPORTE": (SUPPORT_SHEET,),
        "AGENDAMENTOS": (OPERATIONS_SHEET,), "CADASTRAR": (IMPORTS_SHEET,),
    }[section]
    try:
        with st.spinner("Carregando a base..."):
            tables = read_tables(spreadsheet_id, local_path, names)
            if IMPORTS_SHEET in tables and not set(IMPORT_COLUMNS).issubset(tables[IMPORTS_SHEET].columns):
                raise ValueError("Cabeçalhos de importações incompatíveis.")
            operations = prepare_operations(tables[OPERATIONS_SHEET]) if OPERATIONS_SHEET in tables else None
            support = prepare_support(tables[SUPPORT_SHEET]) if SUPPORT_SHEET in tables else None
    except (gspread.WorksheetNotFound, KeyError, ValueError):
        logging.exception("Esquema de assistência incompatível")
        st.error("A planilha configurada não tem a estrutura migrada. Confira as abas e os cabeçalhos da nova base.")
        return
    except Exception:
        logging.exception("Falha ao ler a base de assistência")
        st.error("Não foi possível carregar a base. Confira o acesso à planilha e tente novamente.")
        return

    if section == "CADASTRAR":
        render_imports(tables[IMPORTS_SHEET], spreadsheet_id, bool(local_path))
        return
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    frames = [frame for frame in (operations, *(support or ())) if frame is not None]
    bounds, previous = filters_period(today, frames)
    if section == "RESUMO":
        render_summary(operations, support[0], bounds, previous)
    elif section == "SUPORTE":
        render_support(*support, bounds)
    else:
        render_operations(operations, bounds)


main()
