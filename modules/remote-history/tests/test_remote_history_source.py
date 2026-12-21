"""The remote history source against the stub, in-process, and its failures."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from remote_data_stub import STATIONS, create_app

from pydantic import ValidationError

from pswamp_core.playable import Playable
from pswamp_core.settings import MissingSettingError
from pswamp_core.sources import SourceModule, SourceSet
from pswamp_core.testing import SourceConformance
from pswamp_core.time_range import TimeRange
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.remote_history import RemoteHistory

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
HEADER = PmuHeader(
    station=["A", "A", "B", "B"],
    channel=["V", "f", "V", "f"],
    measurement=["V_Magnitude", "f", "V_Magnitude", "f"],
    units=["kV", "Hz", "kV", "Hz"],
    data_rate=50.0,
)
FRAMES = [
    PmuFrame(timestamp=T0 + timedelta(milliseconds=20 * i), mRID="remote", header=HEADER, values=[400.0, 50.0, 400.0, 50.0])
    for i in range(20)
]


class Served(SourceModule):
    """The coverage used by the stub's synthetic station stream."""

    name = "served-frames"
    kind = "history"

    def coverage(self) -> TimeRange:
        return TimeRange(FRAMES[0].timestamp, FRAMES[-1].timestamp + timedelta(milliseconds=20))

    def read(self, start=None, end=None):
        for record in FRAMES:
            if TimeRange(start, end).contains(record.timestamp):
                yield record


@pytest.mark.parametrize("start_index", [0, 5])
async def test_the_stub_preserves_outages_when_seeking_and_paging(start_index):
    class WithOutage(Served):
        def read(self, start=None, end=None):
            for record in super().read(start, end):
                if not FRAMES[3].timestamp <= record.timestamp < FRAMES[15].timestamp:
                    yield record

    remote = over(create_app(WithOutage("served")), page=4)
    got = [frame async for frame in remote.aread(FRAMES[start_index].timestamp)]
    expected = FRAMES[:3] + FRAMES[15:] if start_index == 0 else FRAMES[15:]
    assert [frame.timestamp for frame in got] == [frame.timestamp for frame in expected]


async def test_a_remote_seek_into_the_default_three_day_outage_reports_the_gap():
    from pswamp_models.common import ErrorEvent
    from pswamp_models.player import SeekCommand

    synthetic = pytest.importorskip("pswamp_modules.synthetic_history").SyntheticHistory()
    published = []

    class Sink:
        def publish(self, message):
            published.append(message)

    remote = over(create_app(synthetic), page=4)
    try:
        await remote.start(Sink())
        await remote.ahandle(SeekCommand(at=datetime(2026, 1, 11, tzinfo=timezone.utc)))
        assert remote.last_frame.timestamp == datetime(2026, 1, 13, tzinfo=timezone.utc)
        assert [event.message for event in published if isinstance(event, ErrorEvent)] == ["no data from remote for 2 d"]
    finally:
        await remote.stop()
        await remote._http_client.aclose()


def over(app_or_handler, queries: list | None = None, **settings) -> RemoteHistory:
    """A source whose connection is ``app_or_handler``: the stub app, or a mock
    handler. ``queries`` collects the body of every query it sends."""
    if callable(app_or_handler) and not hasattr(app_or_handler, "routes"):
        transport = httpx.MockTransport(app_or_handler)
    else:
        transport = httpx.ASGITransport(app=app_or_handler)

    async def record(request: httpx.Request) -> None:
        if queries is not None and request.url.path == "/v1/queries" and not request.headers["x-request-id"].endswith(".rate"):
            queries.append(json.loads(request.content))  # the data rate's probe is not a page

    http = httpx.AsyncClient(transport=transport, base_url="http://stub", event_hooks={"request": [record]})
    return RemoteHistory("remote", url="http://stub", http_client=http, **settings)


class TestRemoteHistoryOverTheStub(SourceConformance):
    """The conformance cases, including the sync ``read`` / ``coverage`` that drive
    the async code on a private loop: the in-process stub is loop-agnostic."""

    @pytest.fixture
    def source_under_test(self):
        return over(create_app(Served("served")))

    @pytest.fixture
    def conformance_records(self):
        return FRAMES


class TestRemoteHistoryInPages(SourceConformance):
    """The same, seven records a query: every range is read as several pages."""

    @pytest.fixture
    def source_under_test(self):
        return over(create_app(Served("served")), page=7)

    @pytest.fixture
    def conformance_records(self):
        return FRAMES


class TestTheSampleRecordingFromTheStub(SourceConformance):
    """The stub's synthetic stream over the bundled sample's coverage."""

    @pytest.fixture
    def source_under_test(self):
        sample = pytest.importorskip("pswamp_modules.sample_replay")
        return over(create_app(sample.SampleReplay()))

    @pytest.fixture
    def conformance_records(self):
        sample = pytest.importorskip("pswamp_modules.sample_replay").SampleReplay()
        return [FRAMES[0].model_copy(update={"timestamp": frame.timestamp}) for frame in sample.read()]


def test_a_result_line_has_the_shape_of_its_kind():
    from pswamp_models.remote_data import RESULT_ADAPTER, RecordResponse

    line = RecordResponse.test_record("q", T0, 1, "NO 12345").to_line()
    assert line.endswith(b"\n") and isinstance(RESULT_ADAPTER.validate_json(line), RecordResponse)
    assert json.loads(line)["mRID"] == "q"
    for bad in ({"kind": "record"}, {"kind": "end"}, {"kind": "error"}):
        with pytest.raises(ValidationError):
            RESULT_ADAPTER.validate_python({"mrid": "q", "v": "v1", "ts": T0, **bad})


def test_null_phasor_magnitude_is_missing_on_the_wire_and_in_the_frame():
    from pswamp_models.remote_data import RESULT_ADAPTER, RecordResponse

    record = RecordResponse.test_record("q", T0, 1, "NO 12345")
    data = json.loads(record.to_line())
    data["msg"]["phasors"][2]["magnitude"] = None
    data["msg"]["phasors"][5]["magnitude"] = None
    line = json.dumps(data).encode()

    parsed = RESULT_ADAPTER.validate_json(line)
    assert json.loads(parsed.to_line())["msg"]["phasors"][2]["magnitude"] is None

    source = RemoteHistory(url="u")
    frame = source._frame([source._parse(line, "q")], 50.0)
    data["msg"]["phasors"][2]["magnitude"] = 0.0
    data["msg"]["phasors"][5]["magnitude"] = 0.0
    zero_frame = source._frame([source._parse(json.dumps(data).encode(), "q")], 50.0)
    assert frame.values == zero_frame.values
    assert frame.values[5] is None


@pytest.mark.parametrize("field", ["magnitude", "angle"])
async def test_null_phasor_value_in_rate_probe_and_stream(field):
    from pswamp_models.remote_data import EndMessage, EndResponse, RecordResponse

    record = json.loads(RecordResponse.test_record("q", T0, 1, "NO 12345").to_line())
    record["msg"]["phasors"][2][field] = None
    end = EndResponse(mrid="q", v="v1", ts=T0, kind="end", msg=EndMessage(count=1))
    body = json.dumps(record).encode() + b"\n" + end.to_line()
    source = over(lambda request: httpx.Response(200, content=body))

    frames = [frame async for frame in source.aread()]

    assert len(frames) == 1
    assert frames[0].values[5] is None


async def test_null_frequency_and_rocof_and_other_bank_character():
    from pswamp_models.remote_data import EndMessage, EndResponse, RESULT_ADAPTER, RecordResponse

    record = json.loads(RecordResponse.test_record("q", T0, 1, "NO 12345").to_line())
    record["msg"]["frequency"] = None
    record["msg"]["rocof"] = None
    for phasor in record["msg"]["phasors"]:
        phasor["bank"] = "D"
    line = json.dumps(record).encode()
    parsed = RESULT_ADAPTER.validate_json(line)
    assert parsed.msg.frequency is None and parsed.msg.rocof is None
    end = EndResponse(mrid="q", v="v1", ts=T0, kind="end", msg=EndMessage(count=1))
    source = over(lambda request: httpx.Response(200, content=line + b"\n" + end.to_line()))

    frames = [frame async for frame in source.aread()]

    assert len(frames) == 1
    assert frames[0].values[:2] == [None, None]
    assert all(value is not None for value in frames[0].values[2:])


@pytest.mark.parametrize("index", [0, 3])
def test_null_angle_skips_power_phase_but_keeps_voltage_magnitude(index):
    from pswamp_models.remote_data import RESULT_ADAPTER, RecordResponse

    record = json.loads(RecordResponse.test_record("q", T0, 1, "NO 12345").to_line())
    record["msg"]["phasors"][0]["magnitude"] = 300_000.0
    record["msg"]["phasors"][index]["angle"] = None
    line = json.dumps(record).encode()
    parsed = RESULT_ADAPTER.validate_json(line)
    assert json.loads(parsed.to_line())["msg"]["phasors"][index]["angle"] is None

    source = RemoteHistory(url="u")
    frame = source._frame([source._parse(line, "q")], 50.0)
    record["msg"]["phasors"][index]["magnitude"] = 0.0
    record["msg"]["phasors"][index]["angle"] = 0.0
    without_phase = source._frame([source._parse(json.dumps(record).encode(), "q")], 50.0)
    assert frame.values[2:4] == pytest.approx(without_phase.values[2:4])
    assert frame.values[4] > 20
    if index == 0:
        assert frame.values[5] is None
        assert without_phase.values[4] < 20
    else:
        assert frame.values[5] is not None


def test_all_null_angles_leave_only_voltage_deviation():
    from pswamp_models.remote_data import RecordResponse

    record = json.loads(RecordResponse.test_record("q", T0, 1, "NO 12345").to_line())
    for phasor in record["msg"]["phasors"]:
        phasor["angle"] = None
    source = RemoteHistory(url="u")
    frame = source._frame([source._parse(json.dumps(record).encode(), "q")], 50.0)
    assert frame.values[2:4] == [None, None]
    assert frame.values[4] is not None
    assert frame.values[5] is None


def test_it_is_a_playable_history_source_with_a_required_url():
    assert (RemoteHistory.name, RemoteHistory.kind, RemoteHistory.outputs) == ("remote-history", "history", (PmuFrame,))
    assert issubclass(RemoteHistory, Playable)
    with pytest.raises(MissingSettingError, match="url"):
        RemoteHistory()
    assert RemoteHistory(url="http://x/").url == "http://x" and RemoteHistory(url="u", timeout=5).timeout == 5.0


def test_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("REMOTE_URL", "http://remote-data:8100")
    monkeypatch.setenv("REMOTE_TIMEOUT", "7")
    monkeypatch.setenv("REMOTE_COVERAGE_TIMEOUT", "3")
    source = RemoteHistory.from_env("remote")
    assert (source.source, source.url, source.timeout) == ("remote", "http://remote-data:8100", 7.0)
    assert source.coverage_timeout == 3.0 and RemoteHistory(url="u").coverage_timeout == 10.0


async def test_coverage_waits_no_longer_than_its_own_timeout():
    writers = []

    async def accept_and_say_nothing(reader, writer):
        writers.append(writer)
        await reader.read()  # until the client gives up

    server = await asyncio.start_server(accept_and_say_nothing, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            source = RemoteHistory("remote", url=f"http://127.0.0.1:{port}", http_client=http, coverage_timeout=0.2)
            began = asyncio.get_running_loop().time()
            with pytest.raises(ConnectionError, match="ReadTimeout"):
                await source.acoverage()
            assert asyncio.get_running_loop().time() - began < 2
    finally:
        for writer in writers:
            writer.close()
            await writer.wait_closed()
        server.close()
        await server.wait_closed()


async def test_an_unreachable_service_is_named_in_the_error():
    source = RemoteHistory("remote", url="http://127.0.0.1:9", timeout=2)
    with pytest.raises(ConnectionError, match="127.0.0.1:9"):
        await source.acoverage()


async def test_an_unreachable_service_is_named_when_reading_too():
    source = RemoteHistory("remote", url="http://127.0.0.1:9", timeout=2)
    with pytest.raises(ConnectionError, match="127.0.0.1:9"):
        [r async for r in source.aread()]


def lines(*parts: bytes):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"".join(parts))

    return handler


@pytest.mark.parametrize("id_key", ["mRID", "mrid"])
async def test_remote_request_id_spelling_does_not_change_the_frame_stream_id(id_key):
    from pswamp_models.remote_data import RecordResponse

    record = RecordResponse.test_record("q", T0, 1, "NO 12345")
    envelope = {id_key: "q", "v": "v1", "ts": T0.isoformat()}
    record_line = json.dumps({**envelope, "kind": "record", "msg": record.msg.model_dump(mode="json")})
    end_line = json.dumps({**envelope, "kind": "end", "msg": {"count": 1}})
    body = f"{record_line}\n{end_line}\n".encode()

    frames = [frame async for frame in over(lines(body)).aread()]
    assert [(frame.timestamp, frame.mRID) for frame in frames] == [(T0, "remote")]


async def test_an_error_line_or_a_missing_end_fails_the_stream():
    from pswamp_models.remote_data import ErrorMessage, ErrorResponse, RecordResponse

    record = RecordResponse.test_record("q", FRAMES[0].timestamp, 1, "NO 12345").to_line()
    error = ErrorResponse(mrid="q", v="v1", ts=T0, kind="error", msg=ErrorMessage(message="disk on fire"))
    failed = over(lines(record, error.to_line()))
    with pytest.raises(RuntimeError, match="disk on fire"):
        [r async for r in failed.aread()]
    cut = over(lines(record))
    with pytest.raises(RuntimeError, match="without an end line"):
        [r async for r in cut.aread()]


async def test_a_refused_query_says_the_status():
    refused = over(lambda request: httpx.Response(503, text="busy"))
    with pytest.raises(RuntimeError, match="HTTP 503"):
        [r async for r in refused.aread()]


async def test_a_source_set_reads_a_chunk_through_the_service():
    sources = SourceSet([over(create_app(Served("served")))])
    coverage = await sources.coverage()
    chunk = [f async for f in await sources.consume(coverage.start, FRAMES[3].timestamp)]
    assert [f.timestamp for f in chunk] == [f.timestamp for f in FRAMES[:3]]
    await sources.close()


# --- pages ---------------------------------------------------------------------------

MICROSECOND = timedelta(microseconds=1)


def starts(queries: list) -> list:
    return [None if q["start"] is None else datetime.fromisoformat(q["start"]) for q in queries]


def serving(frames, *, honour_start=True):
    """A service that ignores ``limit``: every record from the start on, then the end line."""

    def handler(request: httpx.Request) -> httpx.Response:
        from pswamp_models.remote_data import EndMessage, EndResponse, RecordResponse

        start = json.loads(request.content)["start"]
        start = None if start is None or not honour_start else datetime.fromisoformat(start)
        sent = [f for f in frames if start is None or f.timestamp >= start]
        body = b"".join(
            RecordResponse.test_record("q", f.timestamp, i, "NO 12345").to_line() for i, f in enumerate(sent, 1)
        )
        end = EndResponse(mrid="q", v="v1", ts=T0, kind="end", msg=EndMessage(count=len(sent)))
        return httpx.Response(200, content=body + end.to_line())

    return handler


def test_a_page_has_a_positive_size():
    from pswamp_models.remote_data import RemoteDataQuery

    assert RemoteHistory(url="u").page == 30000 and RemoteHistory(url="u", page=7).page == 7
    with pytest.raises(ValueError, match="PAGE"):
        RemoteHistory(url="u", page=0)
    with pytest.raises(ValidationError):
        RemoteDataQuery(limit=0)


def test_the_page_size_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("REMOTE_URL", "http://remote-data:8100")
    monkeypatch.setenv("REMOTE_PAGE", "500")
    assert RemoteHistory.from_env("remote").page == 500


def _frames_at(*offsets_ms: int) -> list[PmuFrame]:
    return [PmuFrame(timestamp=T0 + timedelta(milliseconds=ms), mRID="remote", header=HEADER, values=[0.0] * 4) for ms in offsets_ms]


async def test_the_data_rate_is_measured_once_at_the_start_and_every_frame_has_it():
    probes: list = []

    def counting(handler):
        def wrapped(request: httpx.Request) -> httpx.Response:
            if request.headers["x-request-id"].endswith(".rate"):
                probes.append(json.loads(request.content))
            return handler(request)
        return wrapped

    remote = over(counting(serving(_frames_at(*range(0, 2000, 100)))))
    first = [f async for f in remote.aread()]
    seek = [f async for f in remote.aread(T0 + timedelta(milliseconds=1500))]
    assert remote.rate == 10.0 and {f.header.data_rate for f in first + seek} == {10.0}
    assert len(first) == 20 and len(seek) == 5
    assert len(probes) == 1 and probes[0]["start"] is None  # from the start of the history, once


async def test_the_data_rate_does_not_depend_on_where_the_first_read_starts():
    remote = over(serving(_frames_at(*range(0, 2000, 100))))
    got = [f async for f in remote.aread(T0 + timedelta(milliseconds=1500))]
    assert len(got) == 5 and {f.header.data_rate for f in got} == {10.0}


async def test_the_data_rate_of_the_stub_is_50():
    got = [f async for f in over(create_app(Served("served"))).aread()]
    assert [f.timestamp for f in got] == [f.timestamp for f in FRAMES]
    assert {f.header.data_rate for f in got} == {50.0}  # 20 ms apart


async def test_an_outage_among_the_first_timestamps_does_not_slow_the_data_rate():
    remote = over(serving(_frames_at(0, 20, 40, 5000, 5020, 5040)))
    assert {f.header.data_rate for f in [f async for f in remote.aread()]} == {50.0}


async def test_a_history_with_one_timestamp_has_the_contracts_rate_and_is_measured_again():
    remote = over(serving(_frames_at(0)))
    got = [f async for f in remote.aread()]
    assert [f.header.data_rate for f in got] == [50.0] and remote.rate is None


async def test_a_range_is_read_in_pages_each_from_after_the_last_record():
    queries: list = []
    got = [f async for f in over(create_app(Served("served")), queries, page=10).aread()]
    assert [f.timestamp for f in got] == [f.timestamp for f in FRAMES]
    # Two station records per frame: ten records give five complete timestamps.
    assert starts(queries) == [None] + [FRAMES[i].timestamp + MICROSECOND for i in (4, 9, 14, 19)]
    assert [q["limit"] for q in queries] == [10] * 5
    assert all("query_id" not in q and "model" not in q for q in queries)


async def test_a_short_page_is_the_last():
    queries: list = []
    got = [f async for f in over(create_app(Served("served")), queries, page=7).aread()]
    assert len(got) == 20 and len(queries) == 6  # five pages of eight station records, then empty


async def test_no_page_is_asked_for_past_the_end_of_the_range():
    queries: list = []
    end = FRAMES[3].timestamp + MICROSECOND
    got = [f async for f in over(create_app(Served("served")), queries, page=7).aread(None, end)]
    assert len(got) == 4 and len(queries) == 1


async def test_a_service_that_ignores_the_limit_is_read_a_page_at_a_time():
    queries: list = []
    got = [f async for f in over(serving(FRAMES), queries, page=7).aread()]
    assert [f.timestamp for f in got] == [f.timestamp for f in FRAMES]
    assert starts(queries) == [None, FRAMES[6].timestamp + MICROSECOND, FRAMES[13].timestamp + MICROSECOND]


async def test_a_service_that_ignores_the_start_is_caught_not_looped_on():
    source = over(serving(FRAMES, honour_start=False), page=7)
    got: list = []
    with pytest.raises(RuntimeError, match="did not move past"):
        async for frame in source.aread():
            got.append(frame)
    assert [f.timestamp for f in got] == [f.timestamp for f in FRAMES[:7]]  # and no repeats


async def test_the_stub_sends_a_page_and_its_end():
    from pswamp_models.remote_data import RESULT_ADAPTER

    query = {"start": T0.isoformat(), "end": (T0 + timedelta(seconds=1)).isoformat(), "limit": 5}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(Served("served"))), base_url="http://stub") as http:
        response = await http.post("/v1/queries", json=query)
    results = [RESULT_ADAPTER.validate_json(line) for line in response.text.splitlines()]
    assert [r.kind for r in results] == ["record"] * 6 + ["end"] and results[-1].msg.count == 6
    assert response.headers["content-type"] == "application/x-ndjson"
    assert [r.msg.ts for r in results[:-1]] == [FRAMES[i // 2].timestamp for i in range(6)]
    assert [r.msg.id for r in results[:-1]] == ["AJAURE_300", "ARENDAL_300"] * 3


async def test_the_stub_yields_one_chunk_per_timestamp():
    from fastapi import Request
    from pswamp_models.remote_data import RemoteDataQuery

    app = create_app(Served("served"), stations=STATIONS[:3])
    endpoint = next(route.endpoint for route in app.routes if route.path == "/v1/queries")
    response = await endpoint(
        RemoteDataQuery(start=T0, end=FRAMES[3].timestamp, limit=4),
        Request({"type": "http", "headers": [(b"x-request-id", b"q")]}),
    )
    chunks = [chunk async for chunk in response.body_iterator]
    assert len(chunks) == 3
    records = [[json.loads(line) for line in chunk.splitlines()] for chunk in chunks[:2]]
    for i, group in enumerate(records):
        assert [datetime.fromisoformat(row["msg"]["ts"].replace("Z", "+00:00")) for row in group] == [FRAMES[i].timestamp] * 3
        assert [row["msg"]["id"] for row in group] == ["AJAURE_300", "ARENDAL_300", "ARRIE_HVDC_420"]
    assert [row["seq"] for group in records for row in group] == list(range(1, 7))
    end = json.loads(chunks[-1])
    assert (end["kind"], end["seq"], end["msg"]["count"]) == ("end", 7, 6)


@pytest.mark.parametrize(("station", "index"), [("AJAURE_300", 0), ("ARENDAL_300", 1), ("ARRIE_HVDC_420", 2), ("OSLO_300", 29)])
@pytest.mark.parametrize("offset_ms", [0, 37, 980, 86_400_013])
def test_a_stub_table_line_is_the_record_of_its_row(station, index, offset_ms):
    """The pre-built line, byte for byte, is ``to_line`` of the record built at its row's instant."""
    from remote_data_stub.app import _TABLE_START, TABLE_ROWS, TABLE_SPAN, RecordTable, _record

    ts, now = T0 + timedelta(milliseconds=offset_ms), datetime(2026, 2, 3, 4, 5, 6, 789)
    built = _record("q-ø", _TABLE_START + RecordTable.row(ts) * (TABLE_SPAN / TABLE_ROWS), 41, station, index)
    expected = built.model_copy(update={"ts": now, "msg": built.msg.model_copy(update={"ts": ts})}).to_line()
    assert RecordTable().line("q-ø", ts, 41, station, index, now) == expected


def test_the_stub_s_stations_are_those_of_the_default_grid():
    """``STATIONS`` is where grids/nordic44 has a PMU measuring the frequency, as
    ``pswamp_core.cim.station_name`` spells it: what the live simulation's stations are called."""
    import re
    from pathlib import Path
    from xml.etree import ElementTree

    grid = Path(__file__).parents[3] / "grids" / "nordic44"
    objects = {}  # id -> {property: text, or the id it refers to}
    for profile in ("EQ", "OP"):
        for element in ElementTree.parse(grid / f"Nordic44-HV_{profile}.xml").getroot():
            attributes = {name.rpartition("}")[2]: value for name, value in element.attrib.items()}
            objects[attributes.get("ID", "")] = {
                child.tag.rpartition("}")[2]: next(iter(child.attrib.values()), child.text or "").lstrip("#") for child in element
            }

    def station(analog: dict) -> str:
        node = objects[objects[analog["Measurement.Terminal"]]["Terminal.ConnectivityNode"]]
        level = objects[node["ConnectivityNode.ConnectivityNodeContainer"]]
        substation = objects[level["VoltageLevel.Substation"]]["IdentifiedObject.name"].strip()
        kv = float(objects[level["VoltageLevel.BaseVoltage"]]["BaseVoltage.nominalVoltage"])
        return f"{re.sub(r'\s+', '_', substation)}_{kv:g}"

    names = [(o.get("IdentifiedObject.name", ""), o) for o in objects.values()]
    measured = {station(o) for name, o in names if name.startswith("PMU_") and name.endswith("_Freq")}
    assert len(STATIONS) == len(measured) and set(STATIONS) == measured


async def test_the_stub_s_records_are_at_their_station_s_voltage():
    import math

    from pswamp_models.remote_data import RESULT_ADAPTER

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"), stations=STATIONS)), base_url="http://stub"
    ) as http:
        listed = (await http.get("/v1/coverage")).json()["stations"]
        response = await http.post("/v1/queries", json={"limit": 1})
    assert [station["id"] for station in listed] == sorted(STATIONS)
    *records, end = [RESULT_ADAPTER.validate_json(line).msg for line in response.text.splitlines()]
    assert end.count == len(STATIONS)
    assert [{"id": record.id, "name": record.name} for record in records] == listed
    for record in records:
        substation, _, kv = record.id.rpartition("_")
        for phasor in record.phasors:
            assert (phasor.station, phasor.kv) == (substation, int(kv))
            assert phasor.name == f"{kv}_{substation}_{phasor.kind}_{phasor.phase}"
            if phasor.kind == "U":
                assert phasor.magnitude == pytest.approx(int(kv) * 1000 / math.sqrt(3), rel=0.05)


@pytest.mark.parametrize("request_id", ["caller-request.1", None])
async def test_the_stub_echoes_or_generates_a_request_id(request_id):
    from uuid import UUID

    from pswamp_models.remote_data import RESULT_ADAPTER

    headers = {} if request_id is None else {"x-request-id": request_id}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"))), base_url="http://stub"
    ) as http:
        response = await http.post("/v1/queries", json={"limit": 1}, headers=headers)
    assert response.status_code == 200
    returned_id = response.headers["x-request-id"]
    if request_id is None:
        assert str(UUID(returned_id)) == returned_id
    else:
        assert returned_id == request_id
    results = [RESULT_ADAPTER.validate_json(line) for line in response.text.splitlines()]
    assert [r.kind for r in results] == ["record", "record", "end"]
    assert all(r.mrid == returned_id for r in results)


async def test_the_source_sends_a_distinct_request_id_for_each_page():
    request_ids: list[str] = []

    async def record(request: httpx.Request) -> None:
        if request.url.path == "/v1/queries" and not request.headers["x-request-id"].endswith(".rate"):
            request_ids.append(request.headers["x-request-id"])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"))),
        base_url="http://stub", event_hooks={"request": [record]},
    ) as http:
        source = RemoteHistory("remote", url="http://stub", http_client=http, page=10)
        frames = [frame async for frame in source.aread()]
    assert len(frames) == len(FRAMES)
    assert len(request_ids) == 5
    run_id = request_ids[0].rsplit(".", 1)[0]
    assert run_id
    assert request_ids == [f"{run_id}.{page}" for page in range(1, 6)]


async def test_station_records_become_one_frame_per_timestamp():
    from pswamp_models.remote_data import RecordResponse

    frames = [f async for f in over(create_app(Served("served")), page=1).aread()]
    assert [f.timestamp for f in frames] == [f.timestamp for f in FRAMES]
    assert all(f.header.stations == ["AJAURE_300", "ARENDAL_300"] for f in frames)
    assert all(f.header.data_rate == 50.0 and f.header.n_columns == 12 for f in frames)
    first = RecordResponse.test_record("q", T0, 1, "NO 12345").msg
    assert frames[0].values[:2] == [first.frequency, first.rocof]
    assert frames[0].header.measurement[:6] == ["f", "df", "P", "Q", "v_dev", "VUF"]
    assert frames[0].header.units[:6] == ["Hz", "Hz/s", "MW", "Mvar", "%", "%"]
    assert frames[0].header.station[:6] == ["AJAURE_300"] * 6 and frames[0].header.station[6:] == ["ARENDAL_300"] * 6


def voltage_set(kv, magnitudes, angles, *, station="a", kind="U", tag="", phases=("L1", "L2", "L3")):
    from pswamp_models.remote_data import Phasor

    return [
        Phasor(
            name=f"{kv}_{station}_{kind}{tag}_{phase}", station=station, kv=kv, phase=phase, kind=kind,
            magnitude=magnitudes[phase], angle=angles[phase],
        )
        for phase in phases
    ]


def test_a_station_is_summarised_by_power_voltage_deviation_and_unbalance():
    import math

    from pswamp_models.remote_data import RecordMessage

    nominal = 420_000 / math.sqrt(3)
    angles = {"L1": 10.0, "L2": -110.0, "L3": 130.0}  # a balanced set: L2 120 behind L1, L3 120 ahead
    magnitudes = {"L1": nominal, "L2": 1.05 * nominal, "L3": nominal}  # L2 is 5 % high
    current_angles = {phase: angle - 60 for phase, angle in angles.items()}  # the current lags by 60 degrees
    phasors = voltage_set(420, magnitudes, angles) + voltage_set(
        420, dict.fromkeys(angles, 100.0), current_angles, kind="I"
    )
    record = RecordMessage(ts=T0, id="S", name="S", frequency=50.0, rocof=0.01, phasors=phasors)

    frame = RemoteHistory(url="u")._frame([record], 50.0)

    apparent = 100 * sum(magnitudes.values()) / 1e6
    positive = 1 + 0.05 / 3  # a 5 % error on one phase is a third of it in each sequence
    assert frame.values == pytest.approx([
        50.0,
        0.01,
        apparent * math.cos(math.radians(60)),
        apparent * math.sin(math.radians(60)),
        5.0,
        (0.05 / 3) / positive * 100,
    ])


def test_power_is_what_passes_the_station_whichever_way_the_current_is_counted():
    import math

    from pswamp_models.remote_data import RecordMessage

    nominal = 420_000 / math.sqrt(3)
    angles = {"L1": 0.0, "L2": -120.0, "L3": 120.0}
    voltages = voltage_set(420, dict.fromkeys(angles, nominal), angles)
    flowing_in = voltage_set(420, dict.fromkeys(angles, 100.0), angles, kind="I", tag="1")  # in phase: P > 0
    flowing_out = voltage_set(  # opposite: P < 0, and smaller
        420, dict.fromkeys(angles, 60.0), {phase: angle + 180 for phase, angle in angles.items()}, kind="I", tag="2"
    )
    through = 3 * nominal * 100 / 1e6

    def power(phasors):
        record = RecordMessage(ts=T0, id="S", name="S", frequency=50.0, rocof=0.0, phasors=phasors)
        return RemoteHistory(url="u")._frame([record], 50.0).values[2:4]

    assert power(voltages + flowing_in + flowing_out) == pytest.approx([through, 0.0], abs=1e-9)
    assert power(voltages + flowing_out + flowing_in) == pytest.approx([through, 0.0], abs=1e-9)


def test_a_phasor_with_magnitude_zero_is_treated_as_missing():
    import math

    from pswamp_models.remote_data import RecordMessage

    nominal = 420_000 / math.sqrt(3)
    angles = {"L1": 0.0, "L2": -120.0, "L3": 120.0}
    magnitudes = {"L1": 0.0, "L2": nominal, "L3": nominal}
    record = RecordMessage(ts=T0, id="S", name="S", frequency=50.0, rocof=0.0, phasors=voltage_set(420, magnitudes, angles))

    v_dev, vuf = RemoteHistory(url="u")._frame([record], 50.0).values[4:6]

    assert v_dev == pytest.approx(0.0, abs=1e-9) and vuf is None  # not -100 %, not a ratio of nothing


def test_a_level_missing_a_phase_has_no_unbalance():
    from pswamp_models.remote_data import RecordMessage

    angles = {"L1": 10.0, "L2": -110.0, "L3": 130.0}
    incomplete = voltage_set(420, dict.fromkeys(angles, 242_487.0), angles, phases=("L1", "L2"))
    record = RecordMessage(ts=T0, id="S", name="S", frequency=50.0, rocof=0.0, phasors=incomplete)

    assert RemoteHistory(url="u")._frame([record], 50.0).values[5] is None


def test_a_station_without_phasors_has_only_its_frequency():
    from pswamp_models.remote_data import RecordMessage

    record = RecordMessage(ts=T0, id="S", name="S", frequency=50.0, rocof=0.0, phasors=[])
    assert RemoteHistory(url="u")._frame([record], 50.0).values == [50.0, 0.0, None, None, None, None]


async def test_station_filter_is_applied_before_grouping():
    source = over(create_app(Served("served")))
    everything = [f async for f in source.aread()]
    frames = [f async for f in source.aread(stations=["ARENDAL_300", "not a station"])]
    assert len(frames) == len(FRAMES)
    assert all(f.header.stations == ["ARENDAL_300"] for f in frames)
    assert [f.values for f in frames] == [f.values[6:] for f in everything]  # the filter changes no value


async def test_empty_station_filter_is_rejected():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"))), base_url="http://stub"
    ) as http:
        response = await http.post("/v1/queries", json={"stations": []})
    assert response.status_code == 422
    assert any(error["loc"] == ["body", "stations"] for error in response.json()["detail"])
    with pytest.raises(ValidationError):
        [f async for f in over(create_app(Served("served"))).aread(stations=[])]


async def test_duplicate_stations_and_backwards_timestamps_fail():
    from pswamp_models.remote_data import EndMessage, EndResponse, RecordResponse

    first = RecordResponse.test_record("q", T0, 1, "NO 12345").to_line()
    end = EndResponse(mrid="q", v="v1", ts=T0, kind="end", msg=EndMessage(count=2)).to_line()
    with pytest.raises(RuntimeError, match="duplicate station"):
        [f async for f in over(lines(first, first, end)).aread()]
    earlier = RecordResponse.test_record("q", T0 - timedelta(milliseconds=20), 2, "NO 12345").to_line()
    with pytest.raises(RuntimeError, match="timestamp order"):
        [f async for f in over(lines(first, earlier, end)).aread()]
