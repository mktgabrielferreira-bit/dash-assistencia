"""Visões detalhadas de Suporte e Agendamentos."""

from datetime import timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from assistencia.analises import (
    ACTIVE_BOOKING, COMPLETED, INTERRUPTED, booking_events, booking_times, calendar_periods,
    chat_links, clean_text, elapsed, find_records, metric_row, operation_outcomes, operation_start,
    recorded_values, share, sla_by_group, sla_results, sla_timeline, ticket_deadlines,
)
from assistencia.painel.componentes import COLORS, LABELS, cards, detail_table, multiselects, number, show_period, status_chart, trend
from assistencia.relatorios import OPERATION_TYPES, between, filter_values


def _decimal(value, precision=1):
    return "—" if pd.isna(value) else f"{value:,.{precision}f}".translate(str.maketrans(",.", ".,"))


def _percent(part, total):
    return f"{_decimal(share(part, total))}%" if total else "—"


def _table(frame, height="auto"):
    config = {
        name: st.column_config.NumberColumn(format="%.1f")
        for name in frame if pd.api.types.is_float_dtype(frame[name])
    }
    st.dataframe(frame, width="stretch", hide_index=True, height=height, column_config=config)


def _metrics(rows):
    frame = pd.DataFrame(rows)
    if frame["Registros"].sum():
        _table(frame)
        st.caption("Mediana é o valor central da amostra. P90 é o valor em que 90% dos registros ficam abaixo ou no mesmo nível.")
    else:
        st.info("Os registros filtrados ainda não têm tempos ou avaliações válidos.")


def _count_plot(values, key, *, limit=10):
    clean = clean_text(values)
    counts = clean.dropna().value_counts()
    if counts.empty:
        st.info("Campo sem valores preenchidos no recorte.")
        return
    chart = counts.head(limit).rename_axis("Grupo").reset_index(name="Registros")
    fig = px.bar(chart, x="Registros", y="Grupo", orientation="h", color_discrete_sequence=COLORS)
    fig.update_layout(height=max(230, 95 + len(chart) * 27), margin=dict(l=6, r=8, t=8, b=8), yaxis_title=None)
    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(fig, width="stretch", key=key)
    st.caption(f"{number(clean.notna().sum())} de {number(len(values))} registros preenchidos."
               + (f" Gráfico com os {limit} grupos mais frequentes." if len(counts) > limit else ""))


def _dimensions(frame, fields):
    return [field for field in fields if field in frame and clean_text(frame[field]).notna().any()]


def _distribution(frame, fields, key):
    options = _dimensions(frame, fields)
    if options:
        field = st.selectbox("Agrupar por", options, format_func=lambda item: LABELS.get(item, item.replace("_", " ").capitalize()), key=key)
        _count_plot(frame[field], f"{key}_chart")
        return field
    st.info("Nenhuma dimensão preenchida para este recorte.")
    return None


def _events_over_time(series, bounds, key):
    events = pd.concat([values.rename("Data").to_frame().assign(Evento=event)
                        for event, values in series.items()], ignore_index=True).dropna(subset=["Data"])
    if bounds:
        events = events.loc[events["Data"].dt.date.between(*bounds)]
    if events.empty:
        st.info("Nenhum evento com data no período.")
        return
    buckets = calendar_periods(events["Data"])
    counts = events.groupby([buckets.rename("Período"), "Evento"]).size().reset_index(name="Registros")
    fig = px.bar(counts, x="Período", y="Registros", color="Evento", barmode="group", color_discrete_sequence=COLORS)
    fig.update_layout(height=315, margin=dict(l=4, r=8, t=8, b=4), legend=dict(orientation="h", y=-0.23))
    st.plotly_chart(fig, width="stretch", key=key)


def render_support(tickets, chats, bounds):
    st.title("Suporte")
    show_period(bounds)
    all_ticket_ids = set(clean_text(tickets["ticket_id"]).dropna())
    with st.sidebar.expander("Filtros de suporte"):
        date_field = st.selectbox("Data dos chamados", ("Abertura", "Fechamento"), key="support_date")
        linked = st.checkbox("Somente chats vinculados aos chamados filtrados", key="support_linked")
        common = ["cliente", "responsavel", "origem", "catalogo", "area", "item"]
        common_data = pd.concat([tickets[common].astype("string"), chats[common].astype("string")], ignore_index=True)
        shared = multiselects(common_data, common, "support")
        st.caption("Chamados")
        ticket_filters = multiselects(tickets, ("status", "estagio", "natureza", "causa", "sla_atendimento", "sla_solucao"), "ticket")
        st.caption("Chats")
        chat_filters = multiselects(chats, ("status", "departamento", "categoria_fonte"), "chat")
    if date_field == "Fechamento":
        tickets = tickets.loc[tickets["status"].eq("FECHADO") & tickets["fechado_em"].notna()].assign(
            data_operacional=lambda df: df["fechado_em"]
        )
    tickets = filter_values(between(tickets, bounds), {**shared, **ticket_filters})
    chats = filter_values(between(chats, bounds), {**shared, **chat_filters})
    if linked:
        chats = chats.loc[clean_text(chats["ticket_id"]).isin(set(clean_text(tickets["ticket_id"]).dropna()))]

    if tickets.empty and chats.empty:
        st.info("Nenhum chamado ou chat nos filtros selecionados.")
        return
    view = st.segmented_control(
        "Visão de suporte", ("Visão geral", "Chamados e SLA", "Chats e qualidade", "Registros"),
        default="Visão geral", key="support_view",
    ) or "Visão geral"
    if view == "Chamados e SLA":
        _support_tickets(tickets, bounds)
    elif view == "Chats e qualidade":
        _support_chats(chats, all_ticket_ids, bounds)
    elif view == "Registros":
        _support_records(tickets, chats)
    else:
        _support_overview(tickets, chats, bounds)


def _support_overview(tickets, chats, bounds):
    summary = sla_results(tickets)
    cards([
        ("Chamados", number(len(tickets)), f"{number(tickets['status'].eq('ABERTO').sum())} em aberto"),
        ("Chats", number(len(chats)), f"{number(chats['assumido_em'].notna().sum())} assumidos"),
        *[(f"SLA de {row['SLA'].lower()}", _percent(row["Cumpridos"], row["Avaliados"]),
           f"{number(row['Cumpridos'])} de {number(row['Avaliados'])} avaliados")
          for row in summary.to_dict("records")],
    ])
    combined = pd.concat([
        tickets[["data_operacional", "status"]].assign(tipo="Chamados"),
        chats[["data_operacional", "status"]].assign(tipo="Chats"),
    ], ignore_index=True).rename(columns={"status": "situacao"})
    left, right = st.columns(2)
    with left:
        st.subheader("Aberturas, fechamentos e chats")
        _events_over_time({"Aberturas": tickets["aberto_em"], "Fechamentos": tickets["fechado_em"],
                           "Chats iniciados": chats["iniciado_em"]}, bounds, "support_events")
    with right:
        st.subheader("Distribuição por status")
        status_chart(combined)


def _support_tickets(tickets, bounds):
    if tickets.empty:
        st.info("Nenhum chamado no recorte.")
        return
    opened = tickets.loc[tickets["status"].eq("ABERTO")].copy()
    deadlines = ticket_deadlines(opened)
    reopenings = tickets["reaberturas"].gt(0).sum()
    cards([
        ("Chamados em aberto", number(len(opened)), f"{number(opened['referencia_em'].notna().sum())} com data de referência"),
        ("Sem atendimento no prazo", number(deadlines["atendimento_vencido"].sum()), "Em aberto e sem primeiro atendimento"),
        ("Solução vencida", number(deadlines["solucao_vencida"].sum()), "Entre os chamados em aberto"),
        ("Chamados reabertos", number(reopenings), f"{number(tickets['reaberturas'].sum())} reaberturas registradas"),
    ])
    st.subheader("Cumprimento de SLA")
    summary = sla_results(tickets)
    _table(summary)
    st.caption("O percentual considera SIM e NÃO. A meta é exibida quando há um valor único entre os chamados avaliados.")
    periods = sla_timeline(tickets)
    if not periods.empty and periods["Avaliados"].gt(0).any():
        fig = px.line(periods, x="Periodo", y="Cumprimento (%)", color="SLA", markers=True,
                      hover_data=["Avaliados", "Cumpridos", "Descumpridos"], color_discrete_sequence=COLORS)
        fig.update_yaxes(range=[0, 105], ticksuffix="%")
        fig.update_layout(height=305, xaxis_title="Período", margin=dict(l=5, r=8, t=10, b=5))
        st.plotly_chart(fig, width="stretch", key="sla_evolution")

    st.subheader("Fila de chamados em aberto")
    st.caption("Idade e vencimentos são calculados pela data de referência de cada registro importado.")
    if opened.empty:
        st.info("Nenhum chamado aberto nos filtros selecionados.")
    else:
        queue = opened[["ticket_id", "cliente", "responsavel", "estagio", "aberto_em", "vencimento_solucao_em", "referencia_em"]].join(deadlines)
        queue = queue.sort_values(["solucao_vencida", "atendimento_vencido", "estagio_vencido", "idade_h"], ascending=False)
        _table(queue.rename(columns={**LABELS, "idade_h": "Idade (h)", "atendimento_vencido": "Atendimento vencido",
                                    "solucao_vencida": "Solução vencida", "estagio_vencido": "Estágio vencido"}), 275)

    left, right = st.columns(2)
    with left:
        st.subheader("Volume e SLA por grupo")
        field = _distribution(tickets, ("responsavel", "cliente", "origem", "catalogo", "area", "item", "natureza", "causa", "estagio"), "ticket_dim")
        if field:
            groups = tickets.assign(**{field: clean_text(tickets[field]).fillna("Não informado")})
            _table(sla_by_group(groups, field).sort_values("Chamados", ascending=False, kind="stable"), 310)
    with right:
        st.subheader("Tempos e avaliações dos chamados")
        closed = tickets.loc[tickets["status"].eq("FECHADO")]
        _metrics([
            metric_row("Até o primeiro atendimento (min corridos)", elapsed(tickets["aberto_em"], tickets["primeiro_atendimento_em"])),
            metric_row("Até o fechamento (min corridos)", elapsed(closed["aberto_em"], closed["fechado_em"])),
            metric_row("Duração útil dos fechados (min)", closed["duracao_util_min"]),
            metric_row("Tempo apontado (min)", tickets["tempo_apontado_min"]),
            metric_row("Tempo pendente (min)", tickets["tempo_pendente_min"]),
            metric_row("Avaliação (1–5)", tickets["avaliacao_nota"].where(tickets["avaliacao_nota"].between(1, 5))),
        ])


def _support_chats(chats, all_ticket_ids, bounds):
    if chats.empty:
        st.info("Nenhum chat no recorte.")
        return
    accepted = chats.loc[chats["assumido_em"].notna()]
    canceled = chats["status"].eq("CANCELADO").sum()
    scores = chats["avaliacao_nota"].where(chats["avaliacao_nota"].between(1, 5))
    links = chat_links(chats, all_ticket_ids)
    cards([
        ("Chats iniciados", number(len(chats)), ""),
        ("Chats assumidos", number(len(accepted)), _percent(len(accepted), len(chats)) + " dos chats"),
        ("Chats cancelados", number(canceled), _percent(canceled, len(chats)) + " dos chats"),
        ("Avaliação média", _decimal(scores.mean()), f"{number(scores.count())} avaliações de 1 a 5"),
    ])
    left, right = st.columns(2)
    with left:
        st.subheader("Fluxo de chats")
        _events_over_time({"Iniciados": chats["iniciado_em"], "Assumidos": chats["assumido_em"],
                           "Finalizados": chats["finalizado_em"]}, bounds, "chat_events")
        st.subheader("Volume por grupo")
        _distribution(chats, ("departamento", "responsavel", "origem", "catalogo", "area", "item", "categoria_fonte"), "chat_dim")
    with right:
        st.subheader("Espera e duração")
        _metrics([
            metric_row("Espera útil dos assumidos (min)", accepted["espera_util_min"]),
            metric_row("Duração útil dos assumidos (min)", accepted["duracao_util_min"]),
            metric_row("Até a primeira mensagem (min corridos)", elapsed(chats["iniciado_em"], chats["primeira_mensagem_em"])),
        ])
        st.subheader("Notas e vínculos")
        score_counts = scores.dropna().value_counts().sort_index()
        if not score_counts.empty:
            ratings = score_counts.rename_axis("Nota").reset_index(name="Avaliações")
            fig = px.bar(ratings, x="Nota", y="Avaliações", color_discrete_sequence=COLORS)
            fig.update_xaxes(dtick=1)
            fig.update_layout(height=225, margin=dict(l=8, r=8, t=8, b=8))
            st.plotly_chart(fig, width="stretch", key="chat_ratings")
        _table(links.value_counts().rename_axis("Vínculo na base completa").reset_index(name="Chats"))


def _support_records(tickets, chats):
    view = st.selectbox("Tipo de registro", ("Chamados", "Chats"), key="support_detail")
    query = st.text_input("Buscar ID, cliente ou responsável", key="support_query")
    frame = tickets if view == "Chamados" else chats
    frame = find_records(frame, query, ("ticket_id", "chat_id", "cliente", "responsavel", "descricao_resumida"))
    if frame.empty:
        st.info("Nenhum registro corresponde à busca e aos filtros.")
        return
    st.caption(f"{number(len(frame))} registros encontrados.")
    if view == "Chamados":
        detail_table(frame, ("ticket_id", "cliente", "status", "estagio", "responsavel", "aberto_em",
                             "primeiro_atendimento_em", "fechado_em", "sla_atendimento", "sla_solucao"), "chamados")
    else:
        detail_table(frame, ("chat_id", "ticket_id", "cliente", "status", "responsavel", "departamento",
                             "iniciado_em", "assumido_em", "espera_util_min", "avaliacao_nota"), "chats")


def render_operations(operations, bounds, today):
    st.title("Agendamentos")
    view = st.segmented_control(
        "Visão de agendamentos", ("Visão geral", "Agenda", "Instalações", "Atendimentos", "Registros"),
        default="Visão geral", key="operations_view",
    ) or "Visão geral"
    current = operations
    kinds = {"Agenda": "agendamento", "Instalações": "instalacao", "Atendimentos": "atendimento"}
    if view in kinds:
        current = current.loc[current["tipo_registro"].eq(kinds[view])]
    active_bounds = bounds
    if view == "Agenda":
        scope = st.radio("Período da agenda", ("Período dos filtros", "Próximos 30 dias"),
                         horizontal=True, key="agenda_scope")
        if scope == "Próximos 30 dias":
            active_bounds = (today, today + timedelta(days=29))
            current = current.loc[current["situacao"].isin(ACTIVE_BOOKING)]
    show_period(active_bounds)
    scoped = between(current, active_bounds)
    with st.sidebar.expander("Filtros de agendamentos", expanded=True):
        fields = ("empresa", "situacao", "responsavel_operacional", "cliente", "consultor", "modalidade",
                  "agenda", "tipo_de_instalacao", "tipo_de_atendimento", "plano_operacional", "sistema", "contratual", "uf", "cidade")
        selection = multiselects(scoped, (("tipo",) + fields) if view not in kinds else fields, "operations")
    scoped = filter_values(scoped, selection)
    if scoped.empty:
        st.info("Nenhum registro operacional no período e nos filtros selecionados.")
        return
    if view == "Visão geral":
        _operations_overview(scoped)
    elif view == "Agenda":
        _operations_agenda(scoped, today)
    elif view in ("Instalações", "Atendimentos"):
        _operations_service(scoped, view == "Instalações")
    else:
        _operations_records(scoped)


def _operations_overview(current):
    finished = current["situacao"].isin(COMPLETED).sum()
    cards([
        ("Registros operacionais", number(len(current)), ""),
        ("Concluídos ou finalizados", number(finished), _percent(finished, len(current)) + " do total"),
        ("Cancelados ou ausentes", number(current["situacao"].isin(INTERRUPTED).sum()), ""),
        ("A reagendar", number(current["situacao"].eq("Reagendar").sum()), ""),
    ])
    left, right = st.columns(2)
    with left:
        st.subheader("Evolução mensal")
        trend(current)
    with right:
        st.subheader("Distribuição por status")
        status_chart(current)
    st.subheader("Resultado por tipo de operação")
    _table(operation_outcomes(current).rename(columns={"tipo": "Tipo"}))
    with st.expander("Distribuição por responsável ou localidade"):
        field = _distribution(current, ("responsavel_operacional", "empresa", "uf", "cidade", "modalidade"), "operation_dim")
        if field:
            groups = current.assign(**{field: clean_text(current[field]).fillna("Não informado")})
            _table(operation_outcomes(groups, field).rename(columns={field: "Grupo"}), 310)


def _operations_agenda(agenda, today):
    upcoming = agenda["data_operacional"].dt.date.ge(today) & agenda["situacao"].isin(ACTIVE_BOOKING)
    past_pending = agenda["data_operacional"].dt.date.lt(today) & agenda["situacao"].isin(ACTIVE_BOOKING)
    cards([
        ("Reservas", number(len(agenda)), ""),
        ("Finalizadas", number(agenda["situacao"].eq("Finalizado").sum()), ""),
        ("Faltas", number(agenda["situacao"].eq("Não compareceu").sum()), ""),
        ("Acompanhar", number(upcoming.sum() + past_pending.sum()),
         f"{number(upcoming.sum())} de hoje em diante e {number(past_pending.sum())} com data passada"),
    ])
    left, right = st.columns(2)
    with left:
        st.subheader("Etapas registradas da reserva")
        _table(booking_events(agenda))
        st.caption("Uma reserva pode aparecer em mais de uma etapa. Os totais por status são exclusivos.")
        st.subheader("Antecedência, espera e duração")
        _metrics(booking_times(agenda).to_dict("records"))
    with right:
        st.subheader("Perfil das reservas")
        _distribution(agenda, ("agenda", "agendado_com", "tipo_de_instalacao", "unidade", "uf", "cidade", "situacao"), "agenda_dim")
    st.subheader("Reservas por data")
    daily = agenda.assign(Data=agenda["data_operacional"].dt.normalize()).groupby(["Data", "situacao"]).size().reset_index(name="Reservas")
    fig = px.bar(daily, x="Data", y="Reservas", color="situacao", labels={"situacao": "Status"}, color_discrete_sequence=COLORS)
    fig.update_layout(height=300, margin=dict(l=4, r=8, t=8, b=4), legend=dict(orientation="h", y=-0.26))
    st.plotly_chart(fig, width="stretch", key="agenda_daily")
    st.subheader("Lista da agenda")
    scope = st.selectbox("Mostrar reservas", ("Todas do recorte", "A acompanhar"), key="agenda_list")
    selected = agenda.loc[upcoming | past_pending] if scope == "A acompanhar" else agenda
    if selected.empty:
        st.info("Nenhuma reserva a acompanhar nesse recorte.")
    else:
        detail_table(selected, ("data_operacional", "cliente", "agenda", "situacao", "agendado_com", "tipo_de_instalacao", "senha", "uf"), "agenda")


def _operations_service(current, installation):
    done = current.loc[current["situacao"].isin(COMPLETED)]
    price_field = "valor_da_instalacao" if installation else "valor_cobrado"
    prices = recorded_values(done[price_field])
    monetary = "R$ " + _decimal(prices.sum(), 2) if prices.count() else "—"
    cards([
        ("Instalações" if installation else "Atendimentos técnicos", number(len(current)), ""),
        ("Concluídos", number(len(done)), _percent(len(done), len(current)) + " do total"),
        ("Duração mediana dos concluídos", _decimal(done["duracao_min"].median()) + " min" if done["duracao_min"].count() else "—",
         f"{number(done['duracao_min'].count())} com duração registrada"),
        ("Valor informado nos concluídos", monetary, f"{number(prices.count())} com valor preenchido"),
    ])
    left, right = st.columns(2)
    with left:
        st.subheader("Distribuição por serviço ou equipe")
        fields = (("modalidade", "responsavel_operacional", "consultor", "plano_operacional", "uf", "cidade") if installation
                  else ("tipo_de_atendimento", "responsavel_operacional", "modalidade", "sistema", "contratual", "equipamento", "uf", "cidade"))
        field = _distribution(current, fields, "service_dim")
        if field:
            groups = current.assign(**{field: clean_text(current[field]).fillna("Não informado")})
            _table(operation_outcomes(groups, field).rename(columns={field: "Grupo"}), 305)
    with right:
        st.subheader("Duração por modalidade")
        modality = clean_text(done["modalidade"]).fillna("Não informado")
        durations = [metric_row(name, group["duracao_min"]) for name, group in done.groupby(modality, sort=True)]
        if durations:
            _metrics(durations)
        else:
            st.info("Nenhum serviço concluído no recorte.")
        reason = "motivo_reagendamento" if installation else "motivo_do_atendimento"
        reason_frame = current.loc[current["situacao"].isin(["Reagendar", "Cancelado"])] if installation else current
        st.subheader("Motivos de reagendamento ou cancelamento" if installation else "Motivos de atendimento")
        _count_plot(reason_frame[reason], "service_reasons")
    with st.expander("Horários de início"):
        started = operation_start(current)
        hours = started.loc[clean_text(current["inicio"]).notna()].dt.hour
        if hours.empty:
            st.info("Sem horários de início registrados.")
        else:
            _count_plot(hours.astype("Int64").astype("string").str.zfill(2) + "h", "service_hours", limit=24)
    st.subheader("Registros de instalação" if installation else "Registros de atendimento")
    columns = ("data_operacional", "cliente", "situacao", "responsavel_operacional", "modalidade", "uf",
               "plano_operacional" if installation else "tipo_de_atendimento", "duracao_min", price_field)
    detail_table(current, columns, "instalacoes" if installation else "atendimentos")


def _operations_records(current):
    options = ("Todos", *OPERATION_TYPES.values())
    kind = st.selectbox("Tipo de registro", options, key="operations_detail")
    if kind != "Todos":
        current = current.loc[current["tipo"].eq(kind)]
    query = st.text_input("Buscar cliente, senha, código ou responsável", key="operations_query")
    rows = find_records(current, query, ("cliente", "razao_social", "senha", "codigo_de_venda", "codigo_de_instalacao",
                                          "cv", "cv_instalacao", "responsavel_operacional"))
    if rows.empty:
        st.info("Nenhum registro corresponde à busca e aos filtros.")
        return
    st.caption(f"{number(len(rows))} registros encontrados.")
    detail_table(rows, ("data_operacional", "tipo", "empresa", "cliente", "situacao",
                        "responsavel_operacional", "uf", "duracao_min"), "agendamentos")
