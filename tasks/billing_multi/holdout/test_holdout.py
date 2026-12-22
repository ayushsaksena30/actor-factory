import pytest
from billing.fees import late_fee
from billing.importer import load
from billing.invoice import instalments, plan, statement
from billing.money import parse_amount, split

@pytest.mark.parametrize("text, cents", [
    ("1,234.5", 123450), ("-0.07", -7), ("0", 0), (" 12 ", 1200), ("1,234,567", 123456700), ("1234567.89", 123456789),
    ("0.29", 29), ("1.15", 115), ("90071992547409.93", 9007199254740993), ("-1,000", -100000), ("007", 700),
])
def test_parse(text, cents):
    got = parse_amount(text)
    assert got == cents and type(got) is int

@pytest.mark.parametrize("text", [None, "", "  ", "abc", "1.", ".5", "1.234", "12,34", "1234,567", ",123", "1,234,", "1,,234",
                                  "--1", "+1", "- 1", "1e3", "nan", "inf", "1_000", "$5", "1.5,0", "-", "1 000"])
def test_parse_errors(text):
    with pytest.raises(ValueError):
        parse_amount(text)

@pytest.mark.parametrize("args, want", [((100, 3), [34, 33, 33]), ((-100, 3), [-34, -33, -33]), ((101, 3), [34, 34, 33]),
                                        ((2, 4), [1, 1, 0, 0]), ((-1, 2), [-1, 0]), ((0, 2), [0, 0]), ((7, 1), [7])])
def test_split(args, want):
    assert split(*args) == want

@pytest.mark.parametrize("n", [0, -1])
def test_split_errors(n):
    with pytest.raises(ValueError):
        split(5, n)

def test_importer_still_returns_dollars_and_errors():
    rows = [{"amount": "12.50", "customer": " Ann "}, {"amount": "x", "customer": ""}, {"customer": "Bo"},
            {"amount": "0", "customer": "Cy"}]
    payments, errors = load(rows)
    assert payments == [{"amount": 12.5, "customer": "Ann"}, {"amount": 0.0, "customer": "Cy"}]
    assert all(type(p["amount"]) is float for p in payments)
    assert errors == [(2, "amount"), (2, "customer"), (3, "amount")]

@pytest.mark.parametrize("text, fee", [("50", 0), ("50.00", 0), ("50.01", 100), ("51", 102), ("100", 200), ("99.99", 199),
                                       ("1,000.50", 2001), ("-80", 0), ("", 0), (None, 0), ("junk", 0), ("0.60", 0)])
def test_late_fee_in_cents(text, fee):
    assert late_fee(text) == fee

@pytest.mark.parametrize("total, n, want", [(100, 3, ["33.34", "33.33", "33.33"]), (0.29, 2, ["0.15", "0.14"]),
                                            (1.15, 1, ["1.15"]), (10, 4, ["2.50"] * 4), (-1, 3, ["-0.34", "-0.33", "-0.33"])])
def test_instalments_take_dollars(total, n, want):
    assert instalments(total, n) == want

def test_plan():
    assert plan({"amount": "100", "customer": "A"}, 3) == ["33.34", "33.33", "33.33"]
    assert plan({"amount": "?", "customer": "A"}, 3) == [] and plan({"amount": "5", "customer": " "}, 2) == []

def test_statement():
    rows = [{"amount": "0.10", "customer": "B"}, {"amount": "1,000.05", "customer": "A"}, {"amount": "0.20", "customer": "B"},
            {"amount": "bad", "customer": "C"}]
    assert statement(rows) == ["B: 0.30", "A: 1000.05"]
