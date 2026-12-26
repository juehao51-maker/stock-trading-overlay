from app.grok import extract_stream_delta
from app.sse import format_sse, parse_sse_events


def test_format_and_parse_sse_roundtrip():
    raw = format_sse("meta", {"symbol": "IREN"}) + format_sse("delta", {"text": "偏多"})
    events = parse_sse_events(raw)
    assert events[0][0] == "meta"
    assert "IREN" in events[0][1]
    assert events[1][0] == "delta"


def test_extract_stream_delta_from_responses_api():
    raw = '{"type":"response.output_text.delta","delta":"关键位"}'
    assert extract_stream_delta(raw) == "关键位"
    assert extract_stream_delta("[DONE]") is None
