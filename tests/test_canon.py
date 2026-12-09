import pytest

from reviewbench.canon import CanonicalizationError, canonical_json


def test_key_order_independence():
    a = {"b": 1, "a": 2, "c": {"y": 1, "x": 2}}
    b = {"c": {"x": 2, "y": 1}, "a": 2, "b": 1}
    assert canonical_json(a) == canonical_json(b)


def test_compact_separators_no_whitespace():
    out = canonical_json({"a": 1, "b": [1, 2, 3]})
    assert b" " not in out
    assert out == b'{"a":1,"b":[1,2,3]}'


def test_rejects_top_level_float():
    with pytest.raises(CanonicalizationError):
        canonical_json(1.5)


def test_rejects_nested_float_in_dict():
    with pytest.raises(CanonicalizationError):
        canonical_json({"a": {"b": [1, 2.0, 3]}})


def test_rejects_nested_float_in_list():
    with pytest.raises(CanonicalizationError):
        canonical_json([1, 2, {"x": 0.1}])


def test_allows_bool_not_mistaken_for_float():
    # bool is a subclass of int in Python; must not be rejected as a float.
    out = canonical_json({"flag": True, "other": False})
    assert out == b'{"flag":true,"other":false}'


def test_allows_decimal_strings_in_place_of_floats():
    out = canonical_json({"confidence": "0.8500"})
    assert out == b'{"confidence":"0.8500"}'


def test_unicode_not_escaped():
    out = canonical_json({"text": "café"})
    assert "café".encode("utf-8") in out


def test_rejects_non_string_keys():
    with pytest.raises(CanonicalizationError):
        canonical_json({1: "a"})


def test_rejects_float_in_tuple():
    with pytest.raises(CanonicalizationError):
        canonical_json({"a": (1.0,)})


@pytest.mark.parametrize("obj", [{1.5}, {"a"}, b"bytes"])
def test_unsupported_types_raise_canonicalization_error(obj):
    with pytest.raises(CanonicalizationError):
        canonical_json(obj)


def test_lone_surrogate_raises_canonicalization_error():
    with pytest.raises(CanonicalizationError):
        canonical_json({"t": "\ud800"})


def test_big_int_and_nested_none_serialize():
    out = canonical_json({"big": 10**40, "n": None})
    assert b"10000000000000000000000000000000000000000" in out
    assert b'"n":null' in out
