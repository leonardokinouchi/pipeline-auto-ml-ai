import shutil
import socket
import subprocess
import time
import uuid
import os
import sys
import psutil
from pathlib import Path

import pytest

from conic.config import settings_for
from conic.mock import generate
from conic.mqtt_service import Collector, client_for, encode, topic_for
from conic.storage import Store


def eventually(condition, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.05)
    raise AssertionError("Condição MQTT não foi atendida no prazo")


@pytest.fixture
def broker(tmp_path):
    executable = shutil.which("mosquitto") or "C:/Program Files/Mosquitto/mosquitto.exe"
    if not Path(executable).exists():
        pytest.skip("Mosquitto não encontrado para teste integrado")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp_path / "broker.conf"
    config.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n", encoding="ascii")
    process = subprocess.Popen([executable, "-c", str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    def ready():
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.1):
                return True
        except OSError:
            return False
    def restart():
        nonlocal process
        process.terminate()
        process.wait(timeout=5)
        time.sleep(.3)
        process = subprocess.Popen([executable, "-c", str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        eventually(ready)
        yield port, restart
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_mqtt_delivery_isolation_rejection_and_reconnect(tmp_path, broker):
    port, restart = broker
    stores = [Store(settings_for(env, tmp_path)) for env in ("test", "production")]
    collectors = [Collector(store, port=port, client_id="pytest-" + uuid.uuid4().hex) for store in stores]
    publisher = client_for("pytest-publisher-" + uuid.uuid4().hex)
    try:
        for collector in collectors:
            collector.start()
            assert collector.subscribed.wait(10)
        publisher.connect("127.0.0.1", port)
        publisher.loop_start()
        item = next(generate(1))
        def publish(topic, payload):
            info = publisher.publish(topic, payload, qos=1)
            info.wait_for_publish(timeout=5)
            assert info.is_published()
        publish(topic_for("test"), encode(item))
        publish(topic_for("test"), encode(item))
        publish(topic_for("production"), encode(item))
        publish(topic_for("test"), b"invalid json")
        eventually(lambda: collectors[0].accepted == 1 and collectors[0].rejected == 1 and collectors[1].rejected == 1)
        assert stores[0].summary()["measurements"] == 1
        assert stores[1].summary()["measurements"] == 0
        restart()
        eventually(lambda: collectors[0].subscribed.is_set())
        eventually(lambda: publisher.is_connected())
        publish(topic_for("test"), encode(next(generate(1))))
        eventually(lambda: stores[0].summary()["measurements"] == 2)
    finally:
        publisher.disconnect()
        publisher.loop_stop()
        for collector in collectors:
            collector.stop()


def test_application_launcher_stops_child_processes(tmp_path, broker):
    port, _ = broker
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        dashboard_port = sock.getsockname()[1]
    process = subprocess.Popen([sys.executable, "-m", "conic.cli", "run", "--duration", "8",
                                "--port", str(port), "--dashboard-port", str(dashboard_port)],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env=os.environ | {"CONIC_DATA_DIR": str(tmp_path / "isolated-data")},
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    descendants = []
    try:
        eventually(lambda: len(psutil.Process(process.pid).children(recursive=True)) >= 3)
        descendants = psutil.Process(process.pid).children(recursive=True)
        output, _ = process.communicate(timeout=25)
        assert process.returncode == 0, output.decode(errors="replace")
        eventually(lambda: all(not p.is_running() for p in descendants))
    finally:
        if process.poll() is None:
            for child in psutil.Process(process.pid).children(recursive=True):
                child.kill()
            process.kill()
            process.wait(timeout=5)
