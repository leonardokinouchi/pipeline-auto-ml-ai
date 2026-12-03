import json
import logging
import os
import signal
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt

from conic.storage import Measurement

LOG = logging.getLogger(__name__)


def topic_for(environment):
    if environment not in {"test", "production"}:
        raise ValueError("Ambiente MQTT inválido")
    return f"conic/{environment}/measurements"


def client_for(client_id, durable=False):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                         clean_session=not durable, manual_ack=durable)
    username = os.getenv("CONIC_MQTT_USERNAME")
    if username:
        client.username_pw_set(username, os.getenv("CONIC_MQTT_PASSWORD"))
    if os.getenv("CONIC_MQTT_TLS") == "1":
        client.tls_set(ca_certs=os.getenv("CONIC_MQTT_CA") or None)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    return client


def decode(payload, environment):
    if len(payload) > 8192:
        raise ValueError("Mensagem excede 8 KiB")
    data = json.loads(payload)
    required = {"device_id", "location_id", "collected_at", "sequence", "temperature_c", "pressure_hpa", "source"}
    if not isinstance(data, dict) or not required <= data.keys():
        raise ValueError("Mensagem não contém os campos obrigatórios")
    if any(not isinstance(data[k], str) for k in ["device_id", "location_id", "collected_at", "source"]):
        raise ValueError("Identificadores, horário e origem devem ser textos")
    for key in ("temperature_c", "pressure_hpa"):
        if type(data[key]) not in (int, float):
            raise ValueError("Valores dos sensores devem ser numéricos")
    if environment == "production" and data["source"] != "sensor":
        raise ValueError("Produção aceita apenas mensagens de sensor")
    if environment == "test" and data["source"] != "mock":
        raise ValueError("Tópico de teste aceita apenas mensagens mock")
    item = Measurement(**{k: data[k] for k in required if k != "collected_at"},
                       collected_at=datetime.fromisoformat(data["collected_at"].replace("Z", "+00:00")),
                       event_label=data.get("event_label"))
    item.validate()
    if item.collected_at > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise ValueError("Horário da coleta está no futuro; confira o relógio do dispositivo")
    return item


def encode(item):
    from dataclasses import asdict
    data = asdict(item)
    data["collected_at"] = item.collected_at.isoformat()
    return json.dumps(data, allow_nan=False)


class Collector:
    def __init__(self, store, host="127.0.0.1", port=1883, client_id=None):
        self.store, self.host, self.port = store, host, port
        self.stop_event = threading.Event()
        self.connected = threading.Event()
        self.subscribed = threading.Event()
        self.accepted = self.rejected = 0
        self.last_error = None
        self.client = client_for(client_id or f"conic-collector-{store.settings.environment}", durable=True)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_subscribe = lambda *args: self.subscribed.set()
        self.client.on_message = self.on_message

    def on_connect(self, client, userdata, flags, reason, properties):
        if reason.is_failure:
            self.last_error = str(reason)
            return
        client.subscribe(topic_for(self.store.settings.environment), qos=1)
        self.connected.set()
        LOG.info("Conectado ao MQTT: %s", topic_for(self.store.settings.environment))

    def on_disconnect(self, client, userdata, flags, reason, properties):
        self.connected.clear()
        self.subscribed.clear()
        if reason.is_failure:
            LOG.warning("MQTT desconectado: %s; reconexão automática", reason)

    def on_message(self, client, userdata, message):
        try:
            if message.retain:
                raise ValueError("Medições retidas não são aceitas")
            item = decode(message.payload, self.store.settings.environment)
            self.accepted += self.store.insert_many([item])
            self.client.ack(message.mid, message.qos)
        except (ValueError, TypeError, KeyError, UnicodeError) as error:
            self.rejected += 1
            self.last_error = str(error)
            LOG.warning("Mensagem rejeitada: %s", error)
            self.client.ack(message.mid, message.qos)
        except Exception:
            # Preserve MQTT network thread and surface operational failures in heartbeat/log.
            self.last_error = "Falha de armazenamento; consulte o log"
            LOG.exception("Falha ao armazenar mensagem MQTT")

    def start(self):
        self.store.initialize()
        self.client.connect_async(self.host, self.port, 30)
        self.client.loop_start()

    def stop(self):
        self.stop_event.set()
        self.client.disconnect()
        self.client.loop_stop()

    def run(self):
        from conic.pipeline import score_pending
        self.start()
        signal.signal(signal.SIGINT, lambda *_: self.stop_event.set())
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, lambda *_: self.stop_event.set())
        try:
            while not self.stop_event.wait(2):
                try:
                    for location in self.store.locations():
                        score_pending(self.store, location)
                except Exception:
                    self.last_error = "Falha de inferência; consulte o log"
                    LOG.exception("Falha no ciclo de inferência")
                try:
                    self.store.heartbeat("collector", {"connected": self.connected.is_set(),
                        "subscribed": self.subscribed.is_set(), "accepted": self.accepted,
                        "rejected": self.rejected, "last_error": self.last_error,
                        "host": self.host, "port": self.port})
                except Exception:
                    LOG.exception("Falha no heartbeat")
        finally:
            self.stop()
            self.store.heartbeat("collector", {"connected": False, "stopped": True})


def mock_event(elapsed, scenario):
    if scenario not in {"normal", "anomaly", "mixed"}:
        raise ValueError("Cenário mock inválido")
    return scenario == "anomaly" or (scenario == "mixed" and 360 <= elapsed % 900 < 450)


def simulate(host="127.0.0.1", port=1883, interval=2., count=None, location="sala-demo", scenario="mixed"):
    from conic.mock import values_at
    if interval <= 0 or (count is not None and count <= 0):
        raise ValueError("Intervalo e quantidade devem ser positivos")
    mock_event(0, scenario)
    client = client_for("conic-mock-" + uuid.uuid4().hex[:16])
    ready = threading.Event()
    client.on_connect = lambda c, u, f, reason, p: ready.set() if not reason.is_failure else None
    client.connect(host, port, 30)
    client.loop_start()
    try:
        if not ready.wait(10):
            raise ConnectionError("Não foi possível conectar ao broker MQTT")
        sequence = 0
        started = time.monotonic()
        while count is None or sequence < count:
            now = datetime.now(timezone.utc)
            event = mock_event(time.monotonic() - started, scenario)
            temperature, pressure = values_at(now, event=event)
            item = Measurement("esp32-live-mock", location, now, sequence,
                temperature, pressure,
                "mock", int(event))
            info = client.publish(topic_for("test"), encode(item), qos=1, retain=False)
            info.wait_for_publish(timeout=10)
            if not info.is_published():
                raise ConnectionError("Publicação MQTT não foi confirmada")
            LOG.info("Mock enviado: sequência %s evento=%s", sequence, event)
            sequence += 1
            if count is None or sequence < count:
                time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()
        client.loop_stop()
