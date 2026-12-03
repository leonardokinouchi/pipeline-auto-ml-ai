import pandas as pd
from conic.timezone import local_iso, local_frame, local_report, parse_local, plot_times


def test_brasilia_conversion_preserves_instant_and_crosses_midnight():
    assert local_iso("2026-10-09T11:30:53Z") == "2026-10-09T08:30:53-03:00"
    assert local_iso("2026-10-09T01:00:00Z") == "2026-10-08T22:00:00-03:00"
    assert pd.Timestamp(parse_local("2026-10-09T08:30:53")).tz_convert("UTC") == pd.Timestamp("2026-10-09T11:30:53Z")


def test_presentations_do_not_mutate_original_data():
    frame = pd.DataFrame({"collected_at":["2026-10-09T11:30:53Z"], "temperature_c":[24.]})
    local = local_frame(frame)
    assert local.collected_at.iloc[0].endswith("-03:00")
    assert frame.collected_at.iloc[0].endswith("Z")
    assert plot_times(frame.collected_at).iloc[0] == pd.Timestamp("2026-10-09T08:30:53")
    report = {"created_at":"2026-10-09T11:30:53Z", "selected_model":"LOF", "first_collection":None}
    converted = local_report(report)
    assert converted["created_at"].endswith("-03:00")
    assert converted["first_collection"] is None
    assert report["created_at"].endswith("Z")
