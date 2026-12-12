import pytest

from leadproof.extract import exclude_hit, name_tokens


@pytest.mark.parametrize("entry", ["Acme Pvt Ltd", "Acme Private Limited", "Acme Ltd", "ACME PVT. LTD.", "Acme (I) Pvt Ltd", "Acme India Private Limited", "Acme"])
@pytest.mark.parametrize("page", ["Welcome to Acme Private Limited, Pune.", "acme pvt. ltd. is hiring", "Our partner Acme Ltd", "ACME India Pvt Ltd", "We use acme."])
def test_company_forms_all_match_each_other(entry, page):
    assert exclude_hit(page, [entry]) == entry


def test_pvt_ltd_entry_catches_private_limited_page():
    assert exclude_hit("Zenco Widgets Private Limited makes filters", ["Zenco Widgets Pvt Ltd"])
    assert exclude_hit("Zenco Widgets, Pune", ["Zenco"])
    assert exclude_hit("Parent Group (Zenco Widgets Pvt. Ltd.)", ["Zenco Widgets Pvt Ltd"])


def test_short_acronyms_are_whole_word_only():
    assert exclude_hit("ACMX signed the contract", ["ACMX"])
    assert exclude_hit("an acmx, spokesman", ["ACMX"])
    assert exclude_hit("acmxplatform and acmxs", ["ACMX"]) is None
    assert exclude_hit("our rfids and RFID tags", ["rfid"])             # lowercase keywords keep the early-match behaviour


def test_domains_and_dotted_names():
    assert exclude_hit("see https://www.example-corp.in/about", ["example-corp.in"])
    assert exclude_hit("mail us at hr@example-corp.in", ["example-corp.in"])
    assert exclude_hit("example-corpus labs", ["example-corp.in"]) is None


def test_place_words_are_only_stripped_after_a_legal_suffix():
    assert name_tokens("Bank of India") == ["bank", "of", "india"]
    assert name_tokens("Acme India Pvt Ltd") == ["acme"]
    assert name_tokens("Ltd") == ["ltd"]                                # only suffixes: left alone
    assert exclude_hit("a company called Bank of Japan", ["Bank of India"]) is None


def test_unrelated_names_do_not_match():
    assert exclude_hit("Other Studio Limited is a design studio", ["Zenco Widgets Pvt Ltd"]) is None
    assert exclude_hit("Acme Ltd", ["Ltd"])                             # a suffix-only entry means exactly what it says
