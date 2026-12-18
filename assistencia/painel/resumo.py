"""Resumo para apresentação dos resultados de assistência."""

from html import escape
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from assistencia.analises import operation_outcomes
from assistencia.indicadores import summarize, volume_over_time
from assistencia.painel.componentes import number, status_chart
from assistencia.relatorios import between


CSS = Path(__file__).with_name("resumo.css")
SUPPORT_COLOR = "#45B5F5"
OPERATIONS_COLOR = "#3CCBB6"


def _decimal(value, places=1):
    return "—" if pd.isna(value) else f"{value:.{places}f}".replace(".", ",")


def _percentage(value):
    return "—" if pd.isna(value) else f"{_decimal(value)}%"


def _duration(minutes):
    if pd.isna(minutes):
        return "—"
    if minutes < 1:
        return "< 1 min" if minutes > 0 else "0 min"
    hours, mins = divmod(round(minutes), 60)
    if not hours:
        return f"{mins} min"
    return f"{number(hours)} h {mins:02d} min" if mins else f"{number(hours)} h"


def _date_range(bounds):
    return f"{bounds[0]:%d/%m/%Y} a {bounds[1]:%d/%m/%Y}"


def _heading(bounds, previous_bounds, has_previous):
    period = _date_range(bounds) if bounds else "Todo o período"
    comparison = ""
    if previous_bounds:
        label = "Anterior" if has_previous else "Sem registros para comparar em"
        comparison = f"<small>{label} {_date_range(previous_bounds)}</small>"
    return f"""
        <header class="exec-heading">
            <h1>Resumo executivo</h1>
            <div>{period}{comparison}</div>
        </header>
    """


def _change(value, previous, formatter, direction=0, *, precision=0, percentage=False):
    if previous is None:
        return ""
    before = f"Anterior <b>{escape(formatter(previous))}{'%' if percentage else ''}</b>"
    if value is None:
        return before
    # A diferença deve fechar com os dois valores exibidos na reunião.
    delta = round(value, precision) - round(previous, precision)
    if delta == 0 or formatter(value) == formatter(previous):
        return before
    sign = "+" if delta > 0 else "−"
    tone = ""
    if direction:
        tone = "better" if delta * direction > 0 else "worse"
    difference = escape(formatter(abs(delta))) + (" p.p." if percentage else "")
    return f'{before}<em class="{tone}">{sign}{difference}</em>'


def _card(label, value, detail, change):
    comparison = f"<small>{change}</small>" if change else ""
    return f"""
        <div class="exec-card">
            <span>{escape(label)}</span>
            <strong>{escape(value)}</strong>
            <small>{escape(detail)}</small>
            {comparison}
        </div>
    """


def _highlights(current, previous):
    support = current.volumes["Chamados"] + current.volumes["Chats"]
    rating = current.ratings["Geral"]
    response = current.times["1º atendimento"]
    solution = current.rates["Solução no prazo"]
    cards = [
        _card("Total de registros", number(current.total),
              f"{number(support)} de suporte · {number(current.total - support)} de operação",
              _change(current.total, previous.total if previous else None, number)),
        _card("Nota média do suporte", _decimal(rating.value, 2),
              f"{number(rating.count)} avaliações de 1 a 5" if rating.count else "Sem avaliações",
              _change(rating.value, previous.ratings["Geral"].value if previous else None,
                      lambda value: _decimal(value, 2), direction=1, precision=2)),
        _card("Até o 1º atendimento", _duration(response.value),
              f"Média de {number(response.count)} chamados" if response.count else "Sem tempos registrados",
              _change(response.value, previous.times["1º atendimento"].value if previous else None,
                      _duration, direction=-1)),
        _card("Solução no prazo", _percentage(solution.percent),
              f"{number(solution.part)} de {number(solution.total)} chamados" if solution.total else "Sem prazos avaliados",
              _change(solution.percent, previous.rates["Solução no prazo"].percent if previous else None,
                      _decimal, direction=1, precision=1, percentage=True)),
    ]
    return '<div class="exec-cards">' + "".join(cards) + "</div>"


def _panel(title, headings, rows, note=""):
    header = "".join(f"<th scope='col'>{escape(label)}</th>" for label in headings)
    body = []
    for label, *values in rows:
        cells = "".join(f"<td>{escape(value)}</td>" for value in values)
        body.append(f"<tr><th scope='row'>{escape(label)}</th>{cells}</tr>")
    footer = f"<small>{escape(note)}</small>" if note else ""
    return f"""
        <section class="exec-panel">
            <h2>{escape(title)}</h2>
            <div class="exec-scroll">
                <table aria-label="{escape(title)}">
                    <thead><tr>{header}</tr></thead>
                    <tbody>{''.join(body)}</tbody>
                </table>
            </div>
            {footer}
        </section>
    """


def _quantity(value):
    return "—" if value is None else number(value)


def _comparison(title, current, previous, note):
    headings = ["Atividade", "Atual"]
    if previous:
        headings.extend(["Anterior", "Variação"])
    rows = []
    for label, value in current.items():
        row = [label, _quantity(value)]
        if previous:
            prior = previous[label]
            difference = "—"
            if value is not None and prior is not None:
                difference = f"{value - prior:+,}".replace(",", ".") if value != prior else "0"
            row.extend([_quantity(prior), difference])
        rows.append(row)
    return _panel(title, headings, rows, note)


def _overview(current, previous):
    volume = _comparison(
        "Volume por atividade", current.volumes, previous.volumes if previous else None,
        "O total soma registros. Um chat pode estar ligado a um chamado.",
    )
    attention = _comparison(
        "Pontos de atenção", current.attention, previous.attention if previous else None,
        "O prazo de solução é verificado nos chamados abertos com prazo e referência disponíveis.",
    )
    return f'<div class="exec-pair">{volume}{attention}</div>'


def _performance(current):
    quality = []
    for channel in ("Chamados", "Chats"):
        rating = current.ratings[channel]
        quality.append((f"Nota média · {channel.lower()}", _decimal(rating.value, 2), number(rating.count)))
    for label, ratio in current.rates.items():
        base = f"{number(ratio.part)} de {number(ratio.total)}" if ratio.total else "—"
        quality.append((label, _percentage(ratio.percent), base))
    results = _panel(
        "Qualidade e conclusão", ("Indicador", "Resultado", "Base"), quality,
        "As notas vão de 1 a 5. Os prazos consideram apenas chamados com resultado definido.",
    )
    rows = [(name, _duration(avg.value), number(avg.count)) for name, avg in current.times.items()]
    times = _panel(
        "Tempos médios", ("Etapa", "Média", "Registros"), rows,
        "Tempo corrido nos chamados, tempo útil nos chats assumidos e duração nas operações concluídas.",
    )
    return f'<div class="exec-pair">{results}{times}</div>'


def _outcomes(operations):
    rows = []
    for row in operation_outcomes(operations).to_dict("records"):
        rows.append((
            row["tipo"], number(row["Registros"]), number(row["Concluídos"]),
            _percentage(row["Conclusão (%)"]), number(row["Cancelados"]),
            number(row["Não compareceram"]), number(row["A reagendar"]),
        ))
    return _panel("Resultado das operações",
                  ("Atividade", "Total", "Concluídos", "Conclusão", "Cancelados", "Faltas", "A reagendar"), rows)


def _trend(operations, tickets, chats, bounds):
    counts, frequency = volume_over_time(operations, tickets, chats, bounds)
    if counts.empty:
        return
    frequency_label = {"D": "diária", "W-SUN": "semanal", "M": "mensal"}[frequency]
    st.subheader(f"Evolução {frequency_label} dos registros")
    fmt = "%m/%Y" if frequency == "M" else "%d/%m"
    labels = counts.index.strftime(fmt)
    fig = go.Figure()
    for name, color in (("Suporte", SUPPORT_COLOR), ("Operações", OPERATIONS_COLOR)):
        fig.add_bar(name=name, x=labels, y=counts[name], marker_color=color,
                    hovertemplate=f"{name}  %{{y}}<extra></extra>")
    if len(counts) <= 31:
        totals = counts.sum(axis=1)
        fig.add_scatter(x=labels, y=totals, mode="text", text=totals.where(totals > 0, "").astype(str),
                        textposition="top center", showlegend=False, hoverinfo="skip")
        fig.update_yaxes(range=[0, max(1, totals.max()) * 1.16])
    fig.update_layout(
        height=285, barmode="stack", hovermode="x unified", separators=",.",
        margin=dict(l=4, r=8, t=8, b=0), legend=dict(orientation="h", y=1.15),
        xaxis=dict(type="category", tickmode="array", tickvals=labels[::max(1, (len(labels) + 13) // 14)]),
        yaxis=dict(rangemode="tozero", tickformat=",d", minallowed=0),
    )
    st.plotly_chart(fig, width="stretch", key="summary_trend", config={"displayModeBar": False})


def render_summary(operations, tickets, chats, bounds, previous_bounds):
    frames = operations, tickets, chats
    current_frames = tuple(between(frame, bounds) for frame in frames)
    current = summarize(*current_frames)
    previous = None
    if previous_bounds:
        previous_frames = tuple(between(frame, previous_bounds) for frame in frames)
        if any(not frame.empty for frame in previous_frames):
            previous = summarize(*previous_frames)

    st.html(CSS)
    heading = _heading(bounds, previous_bounds, previous is not None)
    if not current.total:
        st.html(f'<div class="exec-summary">{heading}</div>')
        st.info("Nenhum registro neste período. Selecione outro intervalo ou consulte Todo o período.")
        return
    st.html(f'<div class="exec-summary">{heading}{_highlights(current, previous)}{_overview(current, previous)}</div>')
    _trend(*current_frames, bounds)
    details = _performance(current)
    if not current_frames[0].empty:
        details += _outcomes(current_frames[0])
    st.html(f'<div class="exec-summary">{details}</div>')
    with st.expander("Distribuição por status"):
        operations, tickets, chats = current_frames
        combined = pd.concat([
            operations[["tipo", "situacao"]],
            tickets[["status"]].rename(columns={"status": "situacao"}).assign(tipo="Chamados"),
            chats[["status"]].rename(columns={"status": "situacao"}).assign(tipo="Chats"),
        ], ignore_index=True)
        status_chart(combined)
    with st.expander("Como ler os indicadores"):
        st.markdown(
            "O período usa a abertura do chamado, o início do chat, a data reservada ou a data do serviço. "
            "Os resultados refletem o último status importado desses registros. "
            "A variação nas tabelas é a diferença em quantidade entre os períodos. "
            "A diferença entre percentuais é dada em pontos percentuais (p.p.).\n\n"
            "Cada avaliação válida de chamado ou chat tem o mesmo peso. "
            "Os tempos de primeiro atendimento e fechamento começam na abertura do chamado. "
            "Só entram no tempo de fechamento os chamados fechados. "
            "O traço indica que faltam dados para o cálculo."
        )
