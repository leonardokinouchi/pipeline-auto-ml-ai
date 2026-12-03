from pathlib import Path
from datetime import timedelta

from streamlit.testing.v1 import AppTest

from conic.config import settings_for as real_settings
from conic.mock import generate
from conic.storage import Store
from conic.pipeline import score_pending, active_experiment


def test_dashboard_empty_production_and_training(tmp_path, monkeypatch):
    monkeypatch.setattr("conic.config.settings_for", lambda env: real_settings(env, tmp_path))
    store = Store(real_settings("test", tmp_path))
    store.initialize()
    store.insert_many(generate(600, events=True))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
    app.run()
    assert not app.exception
    next(b for b in app.button if b.label == "Executar treinamento").click().run()
    assert not app.exception
    assert store.experiments("sala-teste")
    assert any("Modelo ativo" in element.value for element in app.success)
    next(s for s in app.selectbox if s.label == "Modelo para ativar").select("Robust baseline")
    next(b for b in app.button if b.label == "Ativar modelo escolhido").click().run()
    assert not app.exception
    assert active_experiment(store, "sala-teste")["report"]["selected_model"] == "Robust baseline"
    assert len(store.experiments("sala-teste")) == 2
    start = store.measurements().collected_at.max().to_pydatetime() + timedelta(minutes=1)
    store.insert_many(generate(10, start=start))
    score_pending(store, "sala-teste")
    app.run()
    assert not app.exception
    assert any(m.label == "Última análise" and m.value != "Aguardando análise" for m in app.metric)
    next(s for s in app.selectbox if s.label == "Base de dados").select("production").run()
    assert not app.exception
    assert not Store(real_settings("production", tmp_path)).locations()
