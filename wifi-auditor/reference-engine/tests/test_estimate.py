"""Tests del calculador de tiempo de descifrado."""

import math

from wifi_auditor.estimate import (
    CHARSETS,
    estimate_bruteforce,
    estimate_dictionary,
    humanize_seconds,
    keyspace_size,
)


def test_keyspace_size():
    assert keyspace_size(10, 4) == 10_000
    assert keyspace_size(62, 8) == 62**8
    assert keyspace_size(0, 8) == 0
    assert keyspace_size(10, 0) == 0


def test_entropy_and_average_is_half():
    est = estimate_bruteforce(CHARSETS["digits"], 8, guesses_per_second=1000)
    assert est.keyspace == 10**8
    assert math.isclose(est.entropy_bits, math.log2(10**8), rel_tol=1e-9)
    assert math.isclose(est.average_seconds, est.worst_case_seconds / 2)


def test_longer_passwords_take_longer():
    short = estimate_bruteforce(CHARSETS["alnum"], 8, 1e6)
    long = estimate_bruteforce(CHARSETS["alnum"], 12, 1e6)
    assert long.worst_case_seconds > short.worst_case_seconds


def test_dictionary_estimate():
    est = estimate_dictionary(14_000_000, guesses_per_second=1e5)
    assert est.keyspace == 14_000_000
    assert math.isclose(est.worst_case_seconds, 140.0)


def test_humanize():
    assert humanize_seconds(0.5) == "500 ms"
    assert "segundo" in humanize_seconds(3)
    assert "año" in humanize_seconds(400 * 24 * 3600)
    assert humanize_seconds(float("inf")) == "prácticamente infinito"
