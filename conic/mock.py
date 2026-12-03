import math
import random
from datetime import datetime, timedelta, timezone

from conic.storage import Measurement


def values_at(moment, seed=42, event=False):
    # Minute-level noise is shared across frequencies so faster publication does
    # not artificially smooth the reference distribution after aggregation.
    rng = random.Random(seed + int(moment.timestamp() // 60))
    phase = 2 * math.pi * moment.timestamp() / 86400
    return (round(24 + 2*math.sin(phase) + rng.gauss(0, .12) + (6 if event else 0), 3),
            round(1013 + 1.5*math.sin(phase/2) + rng.gauss(0, .08) - (4 if event else 0), 3))


def generate(count: int, interval_seconds: int = 60, seed: int = 42,
             location_id: str = "sala-teste", start: datetime | None = None, events: bool = False):
    if count < 1 or interval_seconds < 1:
        raise ValueError("Quantidade e intervalo devem ser positivos")
    start = start if start is not None else datetime.now(timezone.utc) - timedelta(seconds=(count - 1) * interval_seconds)
    for i in range(count):
        event = events and i >= int(count * 0.8) and (i % 100) in range(20, 35)
        moment = start + timedelta(seconds=i * interval_seconds)
        temperature, pressure = values_at(moment, seed, event)
        yield Measurement(
            device_id="esp32-mock", location_id=location_id,
            collected_at=moment, sequence=i,
            temperature_c=temperature,
            pressure_hpa=pressure,
            source="mock",
            event_label=int(event),
        )
