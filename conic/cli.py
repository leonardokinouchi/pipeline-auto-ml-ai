import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
import psutil

from conic.config import PROJECT_ROOT, settings_for
from conic.mock import generate
from conic.storage import Store
from conic.timezone import BRASILIA, local_frame, local_report
from datetime import datetime


def add_environment(parser):
    parser.add_argument("--env", choices=["test", "production"], required=True)


def add_broker(parser):
    parser.add_argument("--host", default=os.getenv("CONIC_MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("CONIC_MQTT_PORT", "1883")))


def run_application(args):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", args.dashboard_port))
        except OSError as error:
            raise ValueError("A porta do painel já está em uso. Encerre a instância anterior ou escolha --dashboard-port.") from error
    with socket.create_connection((args.host, args.port), timeout=5):
        pass
    for environment in ("test", "production"):
        Store(settings_for(environment)).initialize()
    if args.demo:
        from conic.pipeline import train, active_experiment
        store = Store(settings_for("test"))
        if "bmp280-demo" not in store.locations():
            store.insert_many(generate(7200, location_id="bmp280-demo", events=True))
        if active_experiment(store, "bmp280-demo") is None:
            train(store, "bmp280-demo")
    commands = [[sys.executable, "-m", "conic.cli", "collect", "--env", env,
                 "--host", args.host, "--port", str(args.port)] for env in ("test", "production")]
    if args.demo:
        commands.append([sys.executable, "-m", "conic.cli", "simulate", "--host", args.host,
                         "--port", str(args.port), "--location", "bmp280-demo"])
    commands.append([sys.executable, "-m", "streamlit", "run", str(PROJECT_ROOT / "app.py"),
                     "--server.address", "127.0.0.1", "--server.port", str(args.dashboard_port),
                     "--server.headless", "true", "--browser.gatherUsageStats", "false"])
    processes = []
    logs = settings_for("test").database_path.parent.parent / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handles = []
    try:
        for index, command in enumerate(commands):
            handle = (logs / f"service-{index}.log").open("a", encoding="utf-8")
            handles.append(handle)
            processes.append(subprocess.Popen(command, cwd=PROJECT_ROOT, stdout=handle, stderr=subprocess.STDOUT,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        print(f"Painel: http://127.0.0.1:{args.dashboard_port} | Ctrl+C encerra os serviços", flush=True)
        deadline = time.monotonic() + args.duration if args.duration else None
        while deadline is None or time.monotonic() < deadline:
            time.sleep(1)
            for process in processes:
                if process.poll() is not None:
                    raise RuntimeError(f"Um serviço encerrou (código {process.returncode}). Consulte data/logs.")
    except KeyboardInterrupt:
        print("Encerrando serviços...", flush=True)
    finally:
        descendants = []
        for process in processes:
            if process.poll() is None:
                try:
                    descendants.extend(psutil.Process(process.pid).children(recursive=True))
                except psutil.NoSuchProcess:
                    pass
        for child in reversed(descendants):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for handle in handles:
            handle.close()
        _, alive = psutil.wait_procs(descendants, timeout=5)
        for child in alive:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass


def main():
    logging.Formatter.converter = staticmethod(lambda timestamp: datetime.fromtimestamp(timestamp, BRASILIA).timetuple())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [Brasília] %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Pipeline CONIC: temperatura e pressão")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Inicializa bancos separados")
    mock = sub.add_parser("mock", help="Histórico sintético exclusivamente em teste")
    mock.add_argument("--count", type=int, default=7200)
    mock.add_argument("--interval-seconds", type=int, default=60)
    mock.add_argument("--seed", type=int, default=42)
    mock.add_argument("--location", default="bmp280-demo")
    mock.add_argument("--events", action="store_true")
    status = sub.add_parser("status")
    add_environment(status)
    collect = sub.add_parser("collect", help="Coletor contínuo MQTT com inferência")
    add_environment(collect)
    add_broker(collect)
    simulate = sub.add_parser("simulate", help="Mock contínuo MQTT, apenas teste")
    add_broker(simulate)
    simulate.add_argument("--interval", type=float, default=2)
    simulate.add_argument("--count", type=int)
    simulate.add_argument("--location", default="bmp280-demo")
    simulate.add_argument("--scenario", choices=["normal", "anomaly", "mixed"], default="mixed")
    training = sub.add_parser("train")
    add_environment(training)
    training.add_argument("--location", required=True, help="Use __all__ para modelo geral")
    training.add_argument("--false-alarm-rate", type=float, default=.02)
    export = sub.add_parser("export")
    add_environment(export)
    export.add_argument("--location")
    export.add_argument("--output", type=Path, required=True)
    run = sub.add_parser("run", help="Inicia coletores e painel; --demo inclui simulador")
    add_broker(run)
    run.add_argument("--demo", action="store_true")
    run.add_argument("--dashboard-port", type=int, default=8501)
    run.add_argument("--duration", type=float, help="Encerra automaticamente após N segundos (verificação operacional)")
    args = parser.parse_args()
    try:
        if args.command == "run":
            run_application(args)
            return
        if args.command == "simulate":
            from conic.mqtt_service import simulate as publish
            publish(args.host, args.port, args.interval, args.count, args.location, args.scenario)
            return
        if args.command == "init":
            for environment in ("test", "production"):
                store = Store(settings_for(environment))
                store.initialize()
                print(json.dumps(local_report(store.summary()), ensure_ascii=False))
            return
        store = Store(settings_for("test" if args.command == "mock" else args.env))
        store.initialize()
        if args.command == "mock":
            inserted = store.insert_many(generate(args.count, args.interval_seconds, args.seed, args.location, events=args.events))
            print(f"Medições mock inseridas: {inserted}")
        elif args.command == "collect":
            from conic.mqtt_service import Collector
            Collector(store, args.host, args.port).run()
            return
        elif args.command == "train":
            from conic.pipeline import train
            print(json.dumps(local_report(train(store, args.location, args.false_alarm_rate)), indent=2, ensure_ascii=False))
            return
        elif args.command == "export":
            args.output.parent.mkdir(parents=True, exist_ok=True)
            local_frame(store.measurements(args.location)).to_csv(args.output, index=False)
            print(f"CSV exportado: {args.output.resolve()}")
            return
        print(json.dumps(local_report(store.summary()), ensure_ascii=False))
    except (ValueError, OSError, RuntimeError) as error:
        parser.exit(2, f"Erro: {error}\n")


if __name__ == "__main__":
    main()
