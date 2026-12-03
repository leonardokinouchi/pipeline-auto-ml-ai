import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from conic.config import settings_for
from conic.mock import generate
from conic.pipeline import GENERAL, active_experiment, activate_model, train
from conic.storage import Store
from conic.presentation import render_presentation
from conic.timezone import local_frame, local_iso, local_report, parse_local, plot_times

st.set_page_config(page_title="CONIC · Monitoramento ambiental", page_icon="🌡️", layout="wide")
st.markdown("""<style>
.stApp {background: #0c1423;} [data-testid="stMetric"] {background:#142239;padding:18px;border-radius:12px;}
.block-container {padding-top:2rem;} h1,h2,h3 {letter-spacing:-.025em;}
[data-testid="stMetricValue"] {font-size:1.7rem;}
</style>""", unsafe_allow_html=True)
st.title("Monitoramento ambiental")
st.caption("CONIC · ESP32 + BMP280 · Temperatura, pressão e detecção de anomalias")
with st.sidebar:
    st.subheader("Área de trabalho")
    with st.expander("Conectar ESP32 sem roteador"):
        st.markdown("1. Grave o firmware atualizado e conecte o notebook à rede **CONIC-ESP32-…**.\n2. Abra [Configuração do ESP32](http://192.168.4.1). Use usuário **admin** e a senha configurada no firmware.\n3. Use **Usar IP desta conexão**, configure as credenciais MQTT e salve.\n4. Sincronize o relógio pelo botão do portal.\n5. Selecione **Produção** abaixo.")
        st.caption("O Mosquitto deve aceitar conexões da rede do ESP32, com credenciais correspondentes e permissão no firewall. A conexão Wi-Fi pode ficar sem internet; o painel local continua disponível.")
    env = st.selectbox("Base de dados", ["test", "production"], format_func=lambda v: "Teste · dados simulados" if v == "test" else "Produção · sensores reais")
    store = Store(settings_for(env))
    store.initialize()
    if env == "test":
        st.info("Os resultados desta base são sintéticos e servem para validar o software.")
        if st.button("Preparar ambiente de demonstração", width="stretch"):
            if "bmp280-demo" not in store.locations():
                store.insert_many(generate(7200, location_id="bmp280-demo", events=True))
            st.success("Histórico disponível. Abra a aba Experimentos para treinar.")
    locations = store.locations()
    if not locations:
        st.info("Ainda não há medições nesta base. Em produção, confira a conexão do ESP32 e o coletor; veja as instruções acima.")
    location = st.selectbox("Ambiente físico", locations) if locations else None
    st.caption("Coleta e modelos permanecem separados entre teste e produção.")

if location is None:
    render_presentation()
    st.stop()

def experiment_label(experiment):
    report = experiment["report"]
    scope = "Geral" if experiment["location_id"] == GENERAL else experiment["location_id"]
    date = local_iso(experiment["created_at"])[:16].replace("T", " ")
    return f"{scope} · {report['selected_model']} · {date} · {experiment['id'][:8]}"


def render_model():
    st.subheader("Modelo em uso")
    notice = st.session_state.pop("activation_notice", None)
    if notice:
        st.success(notice)
    active = active_experiment(store, location)
    if active is None:
        st.info("Sem modelo ativo. Abra Experimentos para treinar com as medições desta base.")
    else:
        report = active["report"]
        scope = "Todos os ambientes" if active["location_id"] == GENERAL else active["location_id"]
        sources = {"mock": "Simulados", "sensor": "Sensores reais"}
        origin = ", ".join(sources.get(value, value) for value in report.get("sources", []))
        method, data, size = st.columns(3)
        method.caption("Método de detecção")
        method.markdown(f"**{report['selected_model']}**")
        data.metric("Dados de origem", origin or "Sem registro")
        size.metric("Janelas de treino", f"{report['train_samples']:,}".replace(",", "."))
        version = active["id"]
        training_id = report.get("training_experiment_id", version)
        cutoff = report.get("training_data_end", report["data_end"])
        st.caption(f"Escopo {scope} · versão {version[:8]} · dados até "
                   f"{local_iso(cutoff)[:16].replace('T', ' ')} (Brasília)")
        with st.expander("Detalhes do modelo e dos dados"):
            st.write(f"**Versão ativa** · `{version}`")
            st.write(f"**Experimento de treinamento** · `{training_id}`")
            st.write(f"**Janelas** · {report['train_samples']} treino, "
                     f"{report['calibration_samples']} calibração e {report['test_samples']} teste")
            st.write(f"**Fim do período de treino** · {local_iso(report['train_end'])}")
            st.write("**Entradas** · temperatura, pressão, variações por minuto e "
                     "desvios em relação às cinco janelas anteriores com dados.")
            st.write(report["selection_rule"])
            if report.get("unlabelled_reference"):
                st.caption("A referência inclui janelas sem rótulo, tratadas como habituais.")
            st.download_button("Baixar relatório do modelo ativo",
                               json.dumps(local_report(report), indent=2, ensure_ascii=False),
                               file_name=f"modelo-{version}.json", mime="application/json")
            snapshot = Path(active["artifact_path"]).with_suffix(".csv")
            if snapshot.is_file():
                st.download_button("Baixar dados usados no experimento", snapshot.read_bytes,
                                   file_name=f"dados-{training_id}.csv", mime="text/csv")

    history = [experiment for scope in (location, GENERAL) for experiment in store.experiments(scope)
               if experiment["report"].get("pipeline_version") == "1.0.0"
               and experiment["report"].get("aggregation_seconds") == 60]
    if not history:
        return
    versions = {experiment["id"]: experiment for experiment in history}
    active_id = active["id"] if active else None
    with st.expander("Trocar modelo"):
        version = st.selectbox("Experimento de origem", list(versions),
                               index=list(versions).index(active_id) if active_id in versions else 0,
                               format_func=lambda value: experiment_label(versions[value]),
                               key=f"model-origin-{env}-{location}-{active_id}")
        chosen = versions[version]
        selected = chosen["report"]["selected_model"]
        names = [result["model"] for result in chosen["report"]["results"]]
        shadowed = chosen["location_id"] == GENERAL and active is not None and active["location_id"] != GENERAL
        if shadowed:
            st.caption(f"O modelo geral é usado nos ambientes sem modelo próprio. {location} usa um modelo próprio.")
        with st.form(f"activate-{version}"):
            candidate = st.selectbox("Modelo para ativar", names, index=names.index(selected))
            st.caption("A troca usa um modelo já treinado e vale para as próximas medições.")
            submitted = st.form_submit_button("Ativar modelo escolhido", type="primary")
        if submitted:
            try:
                activation = activate_model(store, version, candidate)
                scope = "geral" if chosen["location_id"] == GENERAL else location
                st.session_state["activation_notice"] = (
                    f"Modelo ativo no escopo {scope}: {activation['selected_model']} · versão {activation['id'][:8]}"
                )
                st.rerun()
            except (ValueError, OSError) as error:
                st.error(str(error))


render_model()

monitor, experiments, data_tab, method, presentation = st.tabs(["Monitoramento", "Experimentos", "Dados e eventos", "Metodologia", "Apresentação"])

with presentation:
    render_presentation()


@st.fragment(run_every="5s")
def render_monitor():
    frame = store.measurements(location, limit=1500)
    if frame.empty:
        st.info("Sem medições neste ambiente.")
        return
    last = frame.iloc[-1]
    age = max(0, (datetime.now(timezone.utc)-last.collected_at.to_pydatetime()).total_seconds())
    prediction = store.predictions(location)
    a, b, c, d = st.columns(4)
    a.metric("Temperatura", f"{last.temperature_c:.2f} °C")
    b.metric("Pressão (hPa)", f"{last.pressure_hpa:.2f}")
    c.metric("Última coleta", f"{age:.0f} s atrás" if age < 3600 else f"{age/3600:.1f} h atrás")
    latest = prediction.iloc[0] if not prediction.empty else None
    current = latest is not None and (last.collected_at - pd.Timestamp(latest.collected_at)).total_seconds() <= 120
    d.metric("Última análise", "Anomalia" if current and latest.is_anomaly else "Habitual" if current else "Aguardando análise")
    st.caption("Leituras ao vivo; análise em janelas completas de um minuto. São necessárias cinco janelas anteriores para iniciar a análise.")
    st.caption("Horários exibidos em Brasília (America/Sao_Paulo).")
    if age > 120:
        st.warning("Sem medições recentes. Verifique o dispositivo e o coletor; ausência de dados não é uma anomalia ambiental.")
    recent = frame.tail(600)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=plot_times(recent.collected_at), y=recent.temperature_c, name="Temperatura (°C)", line=dict(color="#5ce0c0")))
    fig.add_trace(go.Scatter(x=plot_times(recent.collected_at), y=recent.pressure_hpa, name="Pressão (hPa)", yaxis="y2", line=dict(color="#8ca8ff")))
    if not prediction.empty:
        alarms = prediction[prediction.is_anomaly.eq(1)].merge(frame, left_on="measurement_id", right_on="id")
        fig.add_trace(go.Scatter(x=plot_times(alarms.collected_at_y), y=alarms.temperature_c, mode="markers", name="Alerta", marker=dict(color="#ff827e", size=9)))
    fig.update_layout(template="plotly_dark", height=380, margin=dict(l=10,r=10,t=20,b=10),
                      paper_bgcolor="#0c1423", plot_bgcolor="#0c1423", yaxis_title="°C",
                      yaxis2=dict(title="hPa", overlaying="y", side="right"), legend=dict(orientation="h"))
    st.plotly_chart(fig, width="stretch")
    if not prediction.empty:
        plot = prediction.sort_values("collected_at")
        fig2 = go.Figure([go.Scatter(x=plot_times(plot.collected_at), y=plot.score, name="Pontuação", line=dict(color="#8ca8ff")),
                          go.Scatter(x=plot_times(plot.collected_at), y=plot.threshold, name="Limiar", line=dict(color="#ff827e", dash="dash"))])
        fig2.update_layout(template="plotly_dark", height=230, margin=dict(l=10,r=10,t=10,b=10), paper_bgcolor="#0c1423", plot_bgcolor="#0c1423")
        st.plotly_chart(fig2, width="stretch")
        st.dataframe(local_frame(prediction.head(30)), hide_index=True, width="stretch")
    with st.expander("Estado da coleta"):
        services = store.services()
        if services:
            status = pd.DataFrame(services)
            status["heartbeat_age_seconds"] = (pd.Timestamp.now(tz="UTC") - pd.to_datetime(status.updated_at, utc=True)).dt.total_seconds().round(1)
            st.dataframe(local_frame(status), hide_index=True, width="stretch")
            if status.heartbeat_age_seconds.max() > 15:
                st.warning("O coletor não atualizou seu estado recentemente.")
        else:
            st.info("Coletor ainda não iniciou nesta base.")


with monitor:
    render_monitor()
with experiments:
    st.subheader("Treinar e comparar")
    st.write("Cada treinamento compara três métodos na mesma divisão temporal. Você pode usar a escolha automática ou ativar manualmente outro método já treinado.")
    general = st.checkbox("Treinar modelo geral com todos os ambientes", value=False)
    if general:
        st.caption("O modelo geral será usado nos ambientes sem modelo local ativo. Modelos locais têm prioridade no monitoramento.")
    rate = st.slider("Taxa alvo de alerta na calibração", .01, .10, .02, .01)
    st.caption("Essa taxa ajusta o limiar no período de referência; não garante a taxa de falsos alarmes futura.")
    if st.button("Executar treinamento", type="primary"):
        try:
            with st.spinner("Preparando dados e comparando métodos..."):
                report = train(store, GENERAL if general else location, rate)
            scope = "geral" if general else location
            st.session_state["activation_notice"] = (
                f"Modelo ativo no escopo {scope}: {report['selected_model']} · versão {report['id'][:8]}"
            )
            st.rerun()
        except (ValueError, OSError) as error:
            st.error(str(error))
    history = store.experiments(GENERAL if general else location)
    if history:
        chosen = st.selectbox("Versão do experimento", history,
            format_func=lambda e: f"{local_iso(e['created_at'])[:19]} · {e['id'][:8]}" + (" · ativação manual" if e["report"].get("activation_type") == "manual" else " · treinamento") + (" · ativo" if e["active"] else ""))
        report = chosen["report"]
        cols = st.columns(3)
        for col, label, key in zip(cols, ["Treino", "Calibração", "Teste independente"], ["train_samples", "calibration_samples", "test_samples"]):
            col.metric(label, report[key])
        st.subheader("Comparação dos três métodos")
        comparison = pd.DataFrame(report["results"])
        metric_labels = {"model":"Método", "validation_f1":"F1 calibração ↑", "precision":"Precisão teste ↑",
                         "recall":"Sensibilidade teste ↑", "f1":"F1 teste ↑",
                         "false_alarms_per_hour":"Falsos alertas/h ↓", "mean_detection_seconds":"Atraso (s) ↓",
                         "training_seconds":"Treino (s) ↓", "inference_ms_per_sample":"Inferência (ms) ↓"}
        st.dataframe(comparison.reindex(columns=list(metric_labels)).rename(columns=metric_labels),
                     hide_index=True, width="stretch")
        st.caption("↑ maior é melhor; ↓ menor é melhor. Compare F1, sensibilidade e falsos alertas em conjunto. O atraso considera apenas eventos detectados.")
        chart = go.Figure()
        for field, label in [("validation_f1", "F1 calibração"), ("f1", "F1 teste independente")]:
            if field in comparison and comparison[field].notna().any():
                chart.add_trace(go.Bar(x=comparison.model, y=comparison[field], name=label))
        if chart.data:
            chart.update_layout(template="plotly_dark", barmode="group", height=280,
                                yaxis=dict(title="F1", range=[0,1]), margin=dict(l=10,r=10,t=10,b=10),
                                paper_bgcolor="#0c1423", plot_bgcolor="#0c1423")
            st.plotly_chart(chart, width="stretch")
        st.caption(report["selection_rule"])
        st.caption("Para o estudo científico, escolha pelos resultados da calibração. Escolher repetidamente pelo teste compromete sua independência; reserve novas medições para avaliar uma escolha manual.")
        if report["unlabelled_reference"]:
            st.warning("Parte do período de referência não foi rotulada; estamos assumindo que representa condições habituais.")
        if any(r["f1"] is None for r in report["results"]):
            st.info("Precisão, sensibilidade e F1 exigem exemplos normais e eventos rotulados no período de teste.")
        st.download_button("Baixar relatório JSON", json.dumps(local_report(report), indent=2, ensure_ascii=False),
                           file_name=f"experimento-{report['id']}.json", mime="application/json")
        with st.expander("Configuração e rastreabilidade"):
            st.json(local_report(report))
    else:
        st.info("Nenhum experimento registrado neste escopo.")
with data_tab:
    frame = store.measurements(location)
    st.subheader("Histórico e registro de eventos")
    st.download_button("Exportar CSV", local_frame(frame).to_csv(index=False), file_name=f"{env}-medicoes.csv", mime="text/csv")
    st.dataframe(local_frame(frame.tail(500).iloc[::-1]), hide_index=True, width="stretch")
    st.caption("Rótulos são usados na avaliação e na identificação do período de referência. Não são entradas dos modelos.")
    with st.form("labels"):
        begin = st.text_input("Início (horário de Brasília)", value=local_iso(frame.collected_at.min()))
        end = st.text_input("Fim (horário de Brasília)", value=local_iso(frame.collected_at.max()))
        label = st.selectbox("Classificação do período", ["Habitual", "Evento controlado", "Desconhecido"])
        submitted = st.form_submit_button("Registrar classificação")
        if submitted:
            try:
                start_dt, end_dt = parse_local(begin), parse_local(end)
                changed = store.label_period(location, start_dt, end_dt, {"Habitual":0,"Evento controlado":1,"Desconhecido":None}[label])
                st.success(f"{changed} medições classificadas. Relatórios anteriores preservam o resultado original; treine uma nova versão para usar novos rótulos.")
            except ValueError as error:
                st.error(str(error))
with method:
    st.subheader("O experimento científico")
    st.markdown("""
    **Pergunta:** modelos por ambiente reduzem falsos alarmes em relação a um modelo geral e a uma referência estatística?

    **Métodos:** referência com escala robusta, Isolation Forest e Local Outlier Factor.
    As leituras são agregadas em minutos completos. Os modelos recebem temperatura, pressão,
    variações por minuto e desvios das cinco janelas anteriores com dados.
    O histórico de dispositivos diferentes não é misturado na criação dessas características.

    **Separação temporal:** 60% dos instantes para treino, 20% para calibração do limiar e 20% para teste independente.
    Eventos conhecidos são excluídos do treino e da calibração. Intervalos superiores a cinco minutos reiniciam as janelas.

    **Seleção automática:** usa somente calibração; o teste é reservado ao relatório.
    Após treinar, apenas medições posteriores ao experimento recebem análises de monitoramento.

    **Métricas:** precisão, sensibilidade, F1, leituras com falso alerta por hora normal observada,
    eventos detectados, atraso médio nos eventos detectados, tempo de treino e custo de inferência.
    Eventos aqui são sequências de leituras rotuladas; valide os registros durante a coleta real.

    **Limites:** resultados simulados verificam o funcionamento do software. A validação científica exige
    coleta real e eventos registrados. A temperatura do BMP280 sofre influência térmica da placa.
    Um alerta indica desvio do padrão aprendido; a causa física exige análise.
    """)
