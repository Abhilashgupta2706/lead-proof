"""offer.signature_lines: your own lines (such as a portfolio link) in every template draft signature."""
def test_signature_lines_appear_once_between_name_and_address(cfg):
    from leadproof import draft, config as cfgmod
    cfg["offer"]["signature_lines"] = ["Portfolio: https://portfolio.example"]
    blk = draft.sender_block(cfg["offer"]).splitlines()
    assert blk[-1].startswith("1 Example Street") and blk[-2] == "Portfolio: https://portfolio.example"
    assert blk.count("Portfolio: https://portfolio.example") == 1
    cfg["offer"]["signature_lines"] = ["a\nb"]
    assert any("signature_lines" in e for e in cfgmod.validate(cfg))

