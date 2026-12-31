"""Bounds for the hand-rolled Douyin IM protobuf codec.

Loaded by file path: importing ``app.browser`` pulls in the browser
manager (patchright), which these pure codec tests do not need.
"""
import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "douyin_im_pb",
    Path(__file__).resolve().parents[1] / "app" / "browser" / "douyin_im_pb.py",
)
pb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pb)


def test_negative_varint_is_rejected_instead_of_looping_forever():
    # cursor=-1 reaches _enc_v via build_history_request (the API layer
    # accepts any int cursor); the old encoder shifted -1 right forever,
    # growing the output buffer until the worker ran out of memory.
    with pytest.raises(ValueError):
        pb.build_history_request("0:1:111111:222222", 1, 123, -1)
    with pytest.raises(ValueError):
        pb._enc_varint(-1)
    with pytest.raises(ValueError):
        pb._enc_varint(1 << 64)


def test_overlong_varint_in_response_is_rejected():
    # A varint is at most 10 bytes for a 64-bit value. The old decoder
    # kept shifting for as many 0x80 bytes as the peer sent, building an
    # arbitrarily large int.
    with pytest.raises((ValueError, IndexError)):
        pb._read_varint(b"\x80" * 64 + b"\x01", 0)
    # ...and through the field parser it must not surface as a value.
    assert pb._get_fields(b"\x08" + b"\x80" * 64 + b"\x01") == {}


def test_truncated_fields_are_not_accepted_as_complete():
    # length-delimited field claiming 5 bytes with only 2 present
    assert pb._get_fields(b"\x0a\x05ab") == {}
    # 64-bit field with only 2 of 8 bytes
    assert pb._get_fields(b"\x09\x01\x02") == {}
    # 32-bit field with only 2 of 4 bytes
    assert pb._get_fields(b"\x0d\x01\x02") == {}
    # a complete field before the truncated one is still returned
    assert pb._get_fields(b"\x08\x01\x0a\x05ab") == {1: [1]}


def test_valid_round_trip_unchanged():
    body = pb.build_history_request("0:1:111111:222222", 1, 123, 456, 50)
    env = pb._get_fields(body)
    assert env[1] == [301]
    inner = pb._get_fields(env[8][0])
    fields = pb._get_fields(inner[301][0])
    assert fields[1] == [b"0:1:111111:222222"]
    assert fields[3] == [123]
    assert fields[5] == [456]
    assert fields[6] == [50]
    assert pb._enc_varint(0) == b"\x00"
    assert pb._read_varint(pb._enc_varint((1 << 64) - 1), 0)[0] == (1 << 64) - 1
