import pytest
from dedupe import dedupe_contacts as d

H = "email,name,phone,updated_at\n"

@pytest.mark.parametrize("text", [None, "", H])
def test_nothing(text):
    assert d(text) == []

def names(body):
    return [r["name"] for r in d(H + body)]

def test_latest_wins_at_first_position():
    assert names("a@x,old,1,2024-01-01\nb@x,b,1,2024-01-01\nA@X ,new,,2024-02-01\n") == ["new", "b"]

def test_older_later_row_loses():
    assert names("a@x,new,1,2024-02-01\na@x,old,1,2024-01-01\n") == ["new"]

def test_tie_filled_fields():
    assert names("a@x,full,1,2024-01-01\na@x,part,,2024-01-01\n") == ["full"]

def test_whitespace_is_not_filled():
    assert names("a@x,full,1,2024-01-01\na@x,part,   ,2024-01-01\n") == ["full"]

def test_full_tie_later_row_wins():
    assert names("a@x,one,1,2024-01-01\na@x,two,2,2024-01-01\n") == ["two"]

def test_three_way_tie():
    assert names("a@x,one,1,2024-01-01\na@x,two,,2024-01-01\na@x,three,3,2024-01-01\n") == ["three"]

def test_blank_date_is_oldest_even_if_fuller():
    assert names("a@x,dated,,2020-01-01\na@x,undated,1,\n") == ["dated"]
    assert names("a@x,undated,1,  \na@x,dated,,2020-01-01\n") == ["dated"]

def test_blank_emails_all_kept_in_place():
    assert names(",n1,,\na@x,a,1,2024-01-01\n  ,n2,,\n,n1,,\nA@x,a2,1,2024-01-02\n") == ["n1", "a2", "n2", "n1"]

def test_values_exact_and_not_filled_in():
    assert d(H + "a@x,Ann,555,2024-01-01\n A@X , Ann ,,2024-03-01\n") == [
        {"email": " A@X ", "name": " Ann ", "phone": "", "updated_at": "2024-03-01"}]

def test_short_row():
    assert d(H + "a@x,Ann\n") == [{"email": "a@x", "name": "Ann", "phone": "", "updated_at": ""}]

def test_quoted_newline_and_comma():
    assert names('a@x,"Ann, \nB",1,2024-01-01\nb@x,b,1,2024-01-01\n') == ["Ann, \nB", "b"]
