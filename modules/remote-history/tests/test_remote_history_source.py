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
        if queries is not None and request.url.path == "/v1/phasors" and not request.headers["x-request-id"].endswith(".rate"):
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
    from pswamp_models.remote_data import RESULT_ADAPTER, PhasorsResponse

    line = PhasorsResponse.test_record("q", T0, 1, ["NO 12345"]).to_line()
    assert line.endswith(b"\n") and isinstance(RESULT_ADAPTER.validate_json(line), PhasorsResponse)
    assert json.loads(line)["mRID"] == "q"
    for bad in ({"kind": "timestamp"}, {"kind": "end"}, {"kind": "error"}):
        with pytest.raises(ValidationError):
            RESULT_ADAPTER.validate_python({"mrid": "q", "v": 1, "ts": T0, **bad})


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
    from pswamp_models.remote_data import PhasorsResponse

    record = PhasorsResponse.test_record("q", T0, 1, ["NO 12345"])
    envelope = {id_key: "q", "v": 1, "ts": T0.isoformat()}
    record_line = json.dumps({**envelope, "kind": "timestamp", "msg": record.msg.model_dump(mode="json")})
    end_line = json.dumps({**envelope, "kind": "end", "msg": {"count": 1}})
    body = f"{record_line}\n{end_line}\n".encode()

    frames = [frame async for frame in over(lines(body)).aread()]
    assert [(frame.timestamp, frame.mRID) for frame in frames] == [(T0, "remote")]


async def test_an_error_line_or_a_missing_end_fails_the_stream():
    from pswamp_models.remote_data import ErrorMessage, ErrorResponse, PhasorsResponse

    record = PhasorsResponse.test_record("q", FRAMES[0].timestamp, 1, ["NO 12345"]).to_line()
    error = ErrorResponse(mrid="q", v=1, ts=T0, kind="error", msg=ErrorMessage(message="disk on fire"))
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
        from pswamp_models.remote_data import EndMessage, EndResponse, PhasorsResponse

        start = json.loads(request.content)["start"]
        start = None if start is None or not honour_start else datetime.fromisoformat(start)
        sent = [f for f in frames if start is None or f.timestamp >= start]
        body = b"".join(
            PhasorsResponse.test_record("q", f.timestamp, i, ["NO 12345"]).to_line() for i, f in enumerate(sent, 1)
        )
        end = EndResponse(mrid="q", v=1, ts=T0, kind="end", msg=EndMessage(count=len(sent)))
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
    # One record per timestamp: ten records are ten frames, then the page from after the last is empty.
    assert starts(queries) == [None] + [FRAMES[i].timestamp + MICROSECOND for i in (9, 19)]
    assert [q["limit"] for q in queries] == [10] * 3
    assert all("query_id" not in q and "model" not in q for q in queries)


async def test_a_short_page_is_the_last():
    queries: list = []
    got = [f async for f in over(create_app(Served("served")), queries, page=7).aread()]
    assert len(got) == 20 and len(queries) == 3  # pages of 7, 7 and 6 records


async def test_a_page_counts_timestamp_records_not_phasor_rows():
    queries: list = []
    remote = over(create_app(Served("served"), stations=STATIONS[:5]), queries, page=4)  # 30 phasor rows in each record
    got = [f async for f in remote.aread()]
    assert [f.timestamp for f in got] == [f.timestamp for f in FRAMES]
    assert [q["limit"] for q in queries] == [4] * 6  # five full pages of four frames, then an empty one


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
        response = await http.post("/v1/phasors", json=query)
    results = [RESULT_ADAPTER.validate_json(line) for line in response.text.splitlines()]
    assert [r.kind for r in results] == ["timestamp"] * 5 + ["end"] and results[-1].msg.count == 5
    assert response.headers["content-type"] == "application/x-ndjson"
    assert [r.msg.ts for r in results[:-1]] == [FRAMES[i].timestamp for i in range(5)]
    first = results[0].msg  # one record holds every station: a voltage and a current row for each of three phases
    assert first.len == 12
    assert first.station == ["AJAURE_300"] * 6 + ["ARENDAL_300"] * 6
    assert first.voltage == [True, False] * 6
    assert first.phasor[:6] == [
        "300_AJAURE_U_L1", "300_AJAURE_I_L1", "300_AJAURE_U_L2", "300_AJAURE_I_L2", "300_AJAURE_U_L3", "300_AJAURE_I_L3"
    ]


async def test_the_stub_yields_one_chunk_per_timestamp():
    from fastapi import Request
    from pswamp_models.remote_data import RemoteDataQuery

    app = create_app(Served("served"), stations=STATIONS[:3])
    endpoint = next(route.endpoint for route in app.routes if route.path == "/v1/phasors")
    response = await endpoint(
        RemoteDataQuery(start=T0, end=FRAMES[3].timestamp, limit=2),
        Request({"type": "http", "headers": [(b"x-request-id", b"q")]}),
    )
    chunks = [chunk async for chunk in response.body_iterator]
    assert len(chunks) == 3  # two timestamps, which is the limit, and the end
    records = [json.loads(chunk) for chunk in chunks[:2]]
    assert [datetime.fromisoformat(row["msg"]["ts"].replace("Z", "+00:00")) for row in records] == [
        FRAMES[0].timestamp, FRAMES[1].timestamp,
    ]
    for row in records:
        stations = row["msg"]["station"]
        assert stations == ["AJAURE_300"] * 6 + ["ARENDAL_300"] * 6 + ["ARRIE_HVDC_420"] * 6
    assert [row["seq"] for row in records] == [1, 2]
    end = json.loads(chunks[-1])
    assert (end["kind"], end["seq"], end["msg"]["count"]) == ("end", 3, 2)


@pytest.mark.parametrize("stations", [
    [("AJAURE_300", 0)],
    [("ARENDAL_300", 1), ("AJAURE_300", 0)],
    [("ARRIE_HVDC_420", 2), ("OSLO_300", 29), ("AJAURE_300", 0)],
])
@pytest.mark.parametrize("offset_ms", [0, 37, 980, 86_400_013])
def test_a_stub_table_line_is_the_record_of_its_row(stations, offset_ms):
    """The pre-built line, byte for byte, is ``to_line`` of the record built at its row's instant."""
    from remote_data_stub.app import _TABLE_START, TABLE_ROWS, TABLE_SPAN, RecordTable, _response

    ts, now = T0 + timedelta(milliseconds=offset_ms), datetime(2026, 2, 3, 4, 5, 6, 789)
    built = _response("q-ø", _TABLE_START + RecordTable.row(ts) * (TABLE_SPAN / TABLE_ROWS), 41, stations)
    expected = built.model_copy(update={"ts": now, "msg": built.msg.model_copy(update={"ts": ts})}).to_line()
    assert RecordTable().line("q-ø", ts, 41, stations, now) == expected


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
        response = await http.post("/v1/phasors", json={"limit": 1})
    assert [station["id"] for station in listed] == sorted(STATIONS)
    *records, end = [RESULT_ADAPTER.validate_json(line).msg for line in response.text.splitlines()]
    assert end.count == 1
    (record,) = records  # one record holds every station
    assert record.len == 6 * len(STATIONS)
    assert sorted(set(record.station)) == sorted(STATIONS)
    for station, phasor, voltage, mag in zip(record.station, record.phasor, record.voltage, record.mag):
        substation, _, kv = station.rpartition("_")
        assert phasor.startswith(f"{kv}_{substation}_{'U' if voltage else 'I'}_L")
        if voltage:
            assert mag == pytest.approx(int(kv) * 1000 / math.sqrt(3), rel=0.1)  # the base stations swing 5 kV


@pytest.mark.parametrize("request_id", ["caller-request.1", None])
async def test_the_stub_echoes_or_generates_a_request_id(request_id):
    from uuid import UUID

    from pswamp_models.remote_data import RESULT_ADAPTER

    headers = {} if request_id is None else {"x-request-id": request_id}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"))), base_url="http://stub"
    ) as http:
        response = await http.post("/v1/phasors", json={"limit": 1}, headers=headers)
    assert response.status_code == 200
    returned_id = response.headers["x-request-id"]
    if request_id is None:
        assert str(UUID(returned_id)) == returned_id
    else:
        assert returned_id == request_id
    results = [RESULT_ADAPTER.validate_json(line) for line in response.text.splitlines()]
    assert [r.kind for r in results] == ["timestamp", "end"]
    assert all(r.mrid == returned_id for r in results)


async def test_the_source_sends_a_distinct_request_id_for_each_page():
    request_ids: list[str] = []

    async def record(request: httpx.Request) -> None:
        if request.url.path == "/v1/phasors" and not request.headers["x-request-id"].endswith(".rate"):
            request_ids.append(request.headers["x-request-id"])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"))),
        base_url="http://stub", event_hooks={"request": [record]},
    ) as http:
        source = RemoteHistory("remote", url="http://stub", http_client=http, page=10)
        frames = [frame async for frame in source.aread()]
    assert len(frames) == len(FRAMES)
    assert len(request_ids) == 3  # pages of 10, 10 and 0 records
    run_id = request_ids[0].rsplit(".", 1)[0]
    assert run_id
    assert request_ids == [f"{run_id}.{page}" for page in range(1, 4)]


async def test_a_timestamp_record_becomes_one_frame():
    from remote_data_stub.app import _response

    frames = [f async for f in over(create_app(Served("served")), page=1).aread()]
    assert [f.timestamp for f in frames] == [f.timestamp for f in FRAMES]
    assert all(f.header.stations == ["AJAURE_300", "ARENDAL_300"] for f in frames)
    assert all(f.header.data_rate == 50.0 and f.header.n_columns == 48 for f in frames)  # 2 stations x 6 phasors x 4
    first = _response("q", T0, 1, [("AJAURE_300", 0), ("ARENDAL_300", 1)]).msg
    assert frames[0].values[:8] == pytest.approx(
        [first.freq[0], first.rocof[0], first.mag[0] / 1000, first.ang[0], first.freq[1], first.rocof[1], first.mag[1], first.ang[1]]
    )
    assert frames[0].header.measurement[:8] == ["f", "df", "V_Magnitude", "V_Angle", "f", "df", "I_Magnitude", "I_Angle"]
    assert frames[0].header.units[:8] == ["Hz", "Hz/s", "kV", "deg", "Hz", "Hz/s", "A", "deg"]
    assert frames[0].header.channel[2:4] == ["300_AJAURE_U_L1", "300_AJAURE_U_L1"]
    assert frames[0].header.channel[6:8] == ["300_AJAURE_I_L1", "300_AJAURE_I_L1"]
    assert frames[0].header.station[:24] == ["AJAURE_300"] * 24 and frames[0].header.station[24:] == ["ARENDAL_300"] * 24


def test_timestamp_phasors_become_pmu_magnitude_and_angle_columns():
    from pswamp_models.remote_data import PhasorsData

    record = PhasorsData(
        ts=T0,
        len=2,
        station=["NO 12345"] * 2,
        phasor=["420_Ba1_U_L1", "420_Ba1_I_L1"],
        voltage=[True, False],
        freq=[50.0] * 2,
        rocof=[0.01] * 2,
        mag=[240_000.0, 12.0],
        ang=[-80.0, -70.0],
    )

    frame = RemoteHistory(url="u")._frame(record, 50.0)

    assert frame.header.station == ["NO 12345"] * 8
    other = record.model_copy(update={"station": ["NO 00042"] * 2})
    assert RemoteHistory(url="u")._frame(other, 50.0).header.station == ["NO 00042"] * 8  # the id as the service wrote it
    assert frame.header.channel == [
        "f", "df", "420_Ba1_U_L1", "420_Ba1_U_L1",
        "f", "df", "420_Ba1_I_L1", "420_Ba1_I_L1",
    ]
    assert frame.header.measurement == [
        "f", "df", "V_Magnitude", "V_Angle",
        "f", "df", "I_Magnitude", "I_Angle",
    ]
    assert frame.header.units == [
        "Hz", "Hz/s", "kV", "deg",
        "Hz", "Hz/s", "A", "deg",
    ]
    assert frame.values == [
        50.0, 0.01, 240.0, -80.0,
        50.0, 0.01, 12.0, -70.0,
    ]


def test_the_layout_comes_with_the_first_record_and_again_only_when_the_rows_change():
    from datetime import timedelta

    from pswamp_models.remote_data import PhasorsResponse
    from pswamp_modules.remote_history.source import _Layouts

    source, layouts = RemoteHistory(url="u"), _Layouts()
    first  = PhasorsResponse.test_record("q", T0, 1, ["NO 12345"]).msg
    later  = PhasorsResponse.test_record("q", T0 + timedelta(milliseconds=20), 2, ["NO 12345"]).msg
    joined = PhasorsResponse.test_record("q", T0 + timedelta(milliseconds=40), 3, ["NO 12345", "NO 54321"]).msg

    _, values, layout = source._columns(first, layouts)
    assert layout is not None and len(values) == len(layout[0]) == 24
    assert source._columns(later, layouts)[2] is None  # the same rows, new values: no layout
    _, values, layout = source._columns(joined, layouts)
    assert layout is not None and len(values) == len(layout[0]) == 48  # a station joined
    assert source._columns(joined, layouts)[2] is None

    renamed = joined.model_copy(update={"phasor": ["x"] + joined.phasor[1:]})
    _, _, layout = source._columns(renamed, layouts)
    assert layout is not None and layout[1][2] == "x"  # the same rows under another label


async def test_one_header_serves_every_frame_of_a_layout():
    frames = [f async for f in over(create_app(Served("served"))).aread()]
    assert len(frames) == len(FRAMES) and len({id(f.header) for f in frames}) == 1
    assert len({f.header.header_id for f in frames}) == 1


def test_timestamp_phasor_arrays_must_match_declared_length():
    from pswamp_models.remote_data import PhasorsData

    record = PhasorsData(
        ts=T0,
        len=1,
        station=[],
        phasor=[],
        voltage=[],
        freq=[],
        rocof=[],
        mag=[],
        ang=[],
    )

    with pytest.raises(RuntimeError, match="declares 1 phasors"):
        RemoteHistory(url="u")._frame(record, 50.0)


async def test_station_filter_limits_the_stations_of_each_frame():
    source = over(create_app(Served("served")))
    everything = [f async for f in source.aread()]
    frames = [f async for f in source.aread(stations=["ARENDAL_300", "not a station"])]
    assert len(frames) == len(FRAMES)
    assert all(f.header.stations == ["ARENDAL_300"] for f in frames)
    assert [f.values for f in frames] == [f.values[24:] for f in everything]  # the filter changes no value


async def test_empty_station_filter_is_rejected():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"))), base_url="http://stub"
    ) as http:
        response = await http.post("/v1/phasors", json={"stations": []})
    assert response.status_code == 422
    assert any(error["loc"] == ["body", "stations"] for error in response.json()["detail"])
    with pytest.raises(ValidationError):
        [f async for f in over(create_app(Served("served"))).aread(stations=[])]


async def test_backwards_timestamps_fail():
    from pswamp_models.remote_data import EndMessage, EndResponse, PhasorsResponse

    first = PhasorsResponse.test_record("q", T0, 1, ["NO 12345"]).to_line()
    end = EndResponse(mrid="q", v=1, ts=T0, kind="end", msg=EndMessage(count=2)).to_line()
    earlier = PhasorsResponse.test_record("q", T0 - timedelta(milliseconds=20), 2, ["NO 12345"]).to_line()
    with pytest.raises(RuntimeError, match="timestamp order"):
        [f async for f in over(lines(first, earlier, end)).aread()]


# --- the wire format: MessagePack by default, NDJSON as the fallback ---------------------


def _frame_of(message) -> bytes:
    """One message of a MessagePack answer: the 4-byte big-endian length, then the map."""
    import msgspec

    body = msgspec.msgpack.encode(message.model_dump(by_alias=True))
    return len(body).to_bytes(4, "big") + body


class Chunked(httpx.AsyncByteStream):
    """A body that arrives ``size`` bytes at a time, so a message may end anywhere in a chunk."""

    def __init__(self, body: bytes, size: int) -> None:
        self.body, self.size = body, size

    async def __aiter__(self):
        for at in range(0, len(self.body), self.size):
            yield self.body[at:at + self.size]


def msgpack_answer(*messages: bytes, size: int | None = None):
    headers = {"content-type": "application/x-msgpack"}
    body = b"".join(messages)
    if size is None:
        return lambda request: httpx.Response(200, headers=headers, content=body)
    return lambda request: httpx.Response(200, headers=headers, stream=Chunked(body, size))


def _msgpack_body(count: int = 2) -> list[bytes]:
    from pswamp_models.remote_data import EndMessage, EndResponse, PhasorsResponse

    records = [
        _frame_of(PhasorsResponse.test_record("q", FRAMES[i].timestamp, i + 1, ["NO 12345"])) for i in range(count)
    ]
    end = EndResponse(mrid="q", v=1, ts=T0, kind="end", msg=EndMessage(count=count))
    return [*records, _frame_of(end)]


async def _read_by_format(wire_format: str, **settings):
    """What the source read, what it asked for, and what the stub answered, over the stub."""
    asked: list[str] = []
    answered: list[str] = []

    async def request_hook(request: httpx.Request) -> None:
        if request.url.path == "/v1/phasors":
            asked.append(request.headers["accept"])

    async def response_hook(response: httpx.Response) -> None:
        if response.request.url.path == "/v1/phasors":
            answered.append(response.headers["content-type"])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(Served("served"), stations=STATIONS[:3])),
        base_url="http://stub", event_hooks={"request": [request_hook], "response": [response_hook]},
    ) as http:
        source = RemoteHistory("remote", url="http://stub", http_client=http, format=wire_format, **settings)
        frames = [frame async for frame in source.aread()]
    return frames, asked, answered


async def test_msgpack_is_asked_for_by_default_with_ndjson_as_the_fallback():
    frames, asked, answered = await _read_by_format("msgpack")
    assert len(frames) == len(FRAMES)
    assert set(answered) == {"application/x-msgpack"}
    assert set(asked) == {"application/x-msgpack, application/x-ndjson;q=0.5"}


async def test_the_json_format_asks_for_ndjson_only():
    frames, asked, answered = await _read_by_format("json")
    assert len(frames) == len(FRAMES)
    assert set(answered) == {"application/x-ndjson"} and set(asked) == {"application/x-ndjson"}


async def test_both_formats_give_the_same_frames():
    packed, _, _ = await _read_by_format("msgpack")
    text, _, _ = await _read_by_format("json")
    assert [(f.timestamp, f.header.header_id, f.values) for f in packed] == [
        (f.timestamp, f.header.header_id, f.values) for f in text
    ]


async def test_a_service_that_answers_ndjson_is_read_as_ndjson_whatever_was_asked():
    from pswamp_models.remote_data import EndMessage, EndResponse, PhasorsResponse

    body = PhasorsResponse.test_record("q", T0, 1, ["NO 12345"]).to_line() + EndResponse(
        mrid="q", v=1, ts=T0, kind="end", msg=EndMessage(count=1)
    ).to_line()
    handler = lambda request: httpx.Response(200, headers={"content-type": "application/x-ndjson; charset=utf-8"}, content=body)  # noqa: E731
    assert RemoteHistory(url="u").format == "msgpack"
    assert len([f async for f in over(handler).aread()]) == 1


@pytest.mark.parametrize("size", [1, 3, 7, 4096])
async def test_msgpack_messages_may_end_anywhere_in_a_chunk(size):
    frames = [f async for f in over(msgpack_answer(*_msgpack_body(2), size=size)).aread()]
    assert [f.timestamp for f in frames] == [FRAMES[0].timestamp, FRAMES[1].timestamp]
    assert all(f.header.stations == ["NO 12345"] for f in frames)


async def test_a_msgpack_error_message_fails_the_stream():
    from pswamp_models.remote_data import ErrorMessage, ErrorResponse

    error = ErrorResponse(mrid="q", v=1, ts=T0, kind="error", msg=ErrorMessage(message="disk on fire"))
    with pytest.raises(RuntimeError, match="disk on fire"):
        [f async for f in over(msgpack_answer(*_msgpack_body(1)[:1], _frame_of(error))).aread()]


async def test_a_msgpack_answer_without_an_end_or_cut_short_fails_the_stream():
    records = _msgpack_body(2)[:2]
    with pytest.raises(RuntimeError, match="without an end line"):
        [f async for f in over(msgpack_answer(*records)).aread()]
    with pytest.raises(RuntimeError, match="in the middle of a message"):
        [f async for f in over(msgpack_answer(*records[:1], records[1][:-5])).aread()]


async def test_a_msgpack_message_the_contract_does_not_describe_fails_the_stream():
    garbage = (1).to_bytes(4, "big") + b"\xc1"  # 0xc1 is never valid MessagePack
    with pytest.raises(RuntimeError, match="does not describe"):
        [f async for f in over(msgpack_answer(garbage)).aread()]


def test_the_format_is_msgpack_unless_set_and_must_be_known(monkeypatch):
    assert RemoteHistory(url="u").format == "msgpack"
    assert RemoteHistory(url="u", format="JSON").format == "json"
    with pytest.raises(ValueError, match="FORMAT"):
        RemoteHistory(url="u", format="xml")
    monkeypatch.setenv("REMOTE_URL", "http://remote-data:8100")
    monkeypatch.setenv("REMOTE_FORMAT", "json")
    assert RemoteHistory.from_env("remote").format == "json"


@pytest.mark.parametrize("accept, media", [
    (None, "application/x-ndjson"),
    ("*/*", "application/x-ndjson"),
    ("application/x-ndjson", "application/x-ndjson"),
    ("application/x-msgpack", "application/x-msgpack"),
    ("application/x-msgpack, application/x-ndjson;q=0.5", "application/x-msgpack"),
    ("application/x-ndjson, application/x-msgpack;q=0.5", "application/x-ndjson"),
    ("application/x-msgpack;q=0, application/x-ndjson", "application/x-ndjson"),
])
def test_the_stub_answers_in_the_format_the_client_prefers(accept, media):
    from remote_data_stub.app import negotiate

    assert negotiate(accept) == media


async def test_the_stub_streams_length_prefixed_msgpack_when_asked():
    import msgspec
    from pswamp_modules.remote_history.source import _split_frames

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(Served("served"))), base_url="http://stub") as http:
        response = await http.post("/v1/phasors", json={"limit": 3}, headers={"accept": "application/x-msgpack"})
    assert response.headers["content-type"] == "application/x-msgpack"
    messages, rest = _split_frames(response.content)
    assert rest == b""
    decoded = [msgspec.msgpack.decode(message) for message in messages]
    assert [m["kind"] for m in decoded] == ["timestamp"] * 3 + ["end"]
    assert [m["msg"]["ts"] for m in decoded[:3]] == [FRAMES[i].timestamp for i in range(3)]
    assert decoded[0]["msg"]["len"] == 12 and decoded[-1]["msg"]["count"] == 3


class TestRemoteHistoryAsNdjson(SourceConformance):
    """The conformance cases again, asking the service for NDJSON."""

    @pytest.fixture
    def source_under_test(self):
        return over(create_app(Served("served")), format="json")

    @pytest.fixture
    def conformance_records(self):
        return FRAMES
