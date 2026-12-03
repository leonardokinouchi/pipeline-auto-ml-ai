"""Project overview for the dashboard and demonstrations."""
import streamlit as st


def render_presentation():
    st.subheader("CONIC · Monitoramento ambiental com IoT e IA")
    st.write("Coletar temperatura e pressão, aprender o comportamento habitual de cada ambiente e identificar mudanças fora desse padrão.")
    st.markdown("### Da coleta ao alerta")
    st.info("BMP280 + ESP32 → Wi-Fi / MQTT → Mosquitto → Coletor Python → SQLite → Modelo local → Painel e alertas")
    st.table([
        {"Etapa": "1 · Medir", "O que acontece": "O BMP280 mede temperatura (°C) e pressão (hPa); o ESP32 identifica o dispositivo e o ambiente.", "Tecnologias": "BMP280 · I²C · ESP32 · Arduino / C++"},
        {"Etapa": "2 · Transmitir", "O que acontece": "O ESP32 envia as leituras pela rede; o broker distribui as mensagens ao coletor.", "Tecnologias": "Wi-Fi · JSON · MQTT com QoS 1 · Mosquitto"},
        {"Etapa": "3 · Armazenar", "O que acontece": "O coletor valida as mensagens e grava o histórico. Teste recebe dados simulados; produção recebe sensores reais.", "Tecnologias": "Python · Paho MQTT · SQLite (bases separadas)"},
        {"Etapa": "4 · Preparar", "O que acontece": "As leituras viram janelas de um minuto, com temperatura, pressão, variações e desvios do histórico recente.", "Tecnologias": "pandas · NumPy · RobustScaler"},
        {"Etapa": "5 · Treinar e comparar", "O que acontece": "Ao solicitar o treino, o sistema compara três métodos e calibra o limite de alerta. É possível ativar um modelo por ambiente ou um geral.", "Tecnologias": "scikit-learn · Referência robusta · Isolation Forest · Local Outlier Factor"},
        {"Etapa": "6 · Monitorar", "O que acontece": "O coletor aplica o modelo ativo às novas janelas. Pontuação acima do limite gera uma classificação de anomalia.", "Tecnologias": "Python na CPU local · Modelos salvos com joblib · SQLite"},
        {"Etapa": "7 · Visualizar", "O que acontece": "O painel mostra leituras, alertas, comparação dos métodos e histórico dos experimentos.", "Tecnologias": "Streamlit · Plotly · Exportação CSV / JSON"},
    ])
    left, right = st.columns(2)
    with left:
        st.markdown("### Como o modelo aprende")
        st.write("Treino local, iniciado pelo botão no painel: 60% do histórico para aprender, 20% para calibrar e 20% para testar, em ordem temporal. Eventos conhecidos são excluídos da referência habitual. Os rótulos ajudam a avaliar os resultados; não são entradas do modelo.")
        st.caption("O ESP32 coleta e transmite. O computador executa o treino e a análise, sem depender de Colab ou CUDA.")
    with right:
        st.markdown("### O que investigamos")
        st.write("Modelos específicos de cada ambiente conseguem reduzir falsos alertas em relação a um modelo geral e à referência estatística?")
        st.write("Comparamos precisão, sensibilidade, F1, falsos alertas por hora e atraso de detecção, além do custo de processamento.")
    st.markdown("### O que já foi desenvolvido")
    st.write("Pipeline de coleta, simulador, bases separadas, treinamento dos três métodos, seleção do modelo ativo e painel de monitoramento. Versões dos modelos e relatórios são preservadas para comparação.")
    st.warning("Etapa atual: demonstração com dados simulados. A validação com ESP32 + BMP280 reais e eventos registrados ainda é necessária para sustentar as conclusões científicas. Um alerta indica desvio do padrão; não identifica sozinho sua causa.")
    st.caption("Horários apresentados em Brasília · Histórico interno em UTC")
