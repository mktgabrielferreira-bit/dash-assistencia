"""Painel Streamlit de assistência, alimentado por importações."""

from contextlib import closing
from datetime import datetime
from hmac import compare_digest
import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import gspread
from google.oauth2.service_account import Credentials
from openpyxl import load_workbook
import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from assistencia.dados.importacao import import_file
from assistencia.dados.schema import (
    IMPORT_COLUMNS, IMPORTS_SHEET, NEXTQS_SOURCE, OPERATIONS_SHEET, SUPPORT_SHEET, TIFLUX_SOURCE,
)
from assistencia.painel.componentes import number
from assistencia.painel.detalhes import render_operations, render_support
from assistencia.painel.resumo import render_summary
from assistencia.periodos import PRESETS, period_bounds
from assistencia.relatorios import prepare_operations, prepare_support


LOGO_PATH = Path(__file__).resolve().parent / "assets" / "nextqs_logo.png"
PAGES = ("RESUMO", "SUPORTE", "AGENDAMENTOS", "CADASTRAR")


def require_password(secrets):
    try:
        expected = secrets.get("app_password") or secrets.get("SENHA_DASH")
    except StreamlitSecretNotFoundError:
        expected = None
    if not expected:
        st.error("Configure a senha de acesso nos secrets para abrir o painel.")
        st.stop()
    if st.session_state.get("authenticated"):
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


def filters_period(today, frames):
    with st.sidebar:
        st.subheader("Filtros")
        if "global_period" not in st.session_state:
            dates = pd.concat([frame["data_operacional"] for frame in frames]).dt.normalize()
            latest = dates.loc[dates.le(pd.Timestamp(today))].max()
            if pd.notna(latest) and latest.date() < today.replace(day=1):
                last_month, _ = period_bounds("Mês anterior", today)
                st.session_state.global_period = "Mês anterior" if latest.date() >= last_month[0] else "Todo o período"
        preset = st.selectbox("Período", PRESETS, key="global_period")
        selection = None
        if preset == "Personalizado":
            all_dates = pd.concat([frame["data_operacional"] for frame in frames]).dropna()
            start = all_dates.min().date() if not all_dates.empty else today
            end = all_dates.max().date() if not all_dates.empty else today
            selection = st.date_input("Intervalo", value=(start, end), format="DD/MM/YYYY", key="global_range")
            if len(selection) != 2:
                st.info("Selecione as duas datas para aplicar o período.")
                st.stop()
        return period_bounds(preset, today, selection)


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
        render_summary(operations, *support, bounds, previous)
    elif section == "SUPORTE":
        render_support(*support, bounds)
    else:
        render_operations(operations, bounds, today)


main()
