"""A site that cannot be reached is tried under other spellings; a page with no address gets its own contact page read. .example domains only."""
import urllib.error

from leadproof.fetch import Fetcher
from leadproof.sources import WebSource

HT = {"Content-Type": "text/html"}
DNS = urllib.error.URLError("[Errno 11001] getaddrinfo failed")
SSL = urllib.error.URLError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")


def page(body):
    return (200, HT, f"<html><head><title>Biz</title></head><body>{body}</body></html>".encode())


class Net:
    def __init__(self, pages, errors=None):
        self.pages, self.errors, self.calls = pages, errors or {}, []

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        if url in self.errors:
            raise self.errors[url]
        return self.pages.get(url, (404, {}, b""))


def run(net, cfg, url="https://biz.example/"):
    f = Fetcher(delay=0, transport=net, sleep=lambda s: None)
    return WebSource().process({"type": "web", "url": url}, f, cfg).candidates[0]


def test_dns_failure_tries_the_other_www_spelling(cfg):
    net = Net({"https://www.biz.example/": page("<p>Hello from Biz.</p><a href='mailto:hi@biz.example'>m</a>")}, {"https://biz.example/robots.txt": DNS, "https://biz.example/": DNS})
    c = run(net, cfg)
    assert c.email == "hi@biz.example" and c.url == "https://www.biz.example/" and c.domain == "biz.example"


def test_certificate_failure_tries_plain_http_and_never_retries_around_robots(cfg):
    net = Net({"http://biz.example/": page("<p>Hello.</p><a href='mailto:hi@biz.example'>m</a>")}, {"https://biz.example/robots.txt": SSL, "https://www.biz.example/robots.txt": SSL})
    assert run(net, cfg).url == "http://biz.example/"
    shake = urllib.error.URLError("_ssl.c:983: The handshake operation timed out")
    net2 = Net({"http://biz.example/": page("<p>Hello.</p>")}, {"https://biz.example/robots.txt": shake, "https://www.biz.example/robots.txt": shake})
    try:
        run(net2, cfg)
    except Exception:
        pass
    assert "http://biz.example/" not in net2.calls                                   # only a refused certificate allows plain http
    blocked = Net({"https://biz.example/robots.txt": (200, {}, b"User-agent: *\nDisallow: /\n")})
    try:
        run(blocked, cfg)
    except Exception as e:
        assert type(e).__name__ == "Blocked"
    assert blocked.calls == ["https://biz.example/robots.txt"]                        # a refusal is final: no other spelling is tried


def test_a_missing_page_is_not_retried(cfg):
    net = Net({})
    try:
        run(net, cfg)
    except RuntimeError as e:
        assert "404" in str(e)
    assert not [c for c in net.calls if "www." in c or c.startswith("http://")]


def test_contact_page_is_read_only_when_the_page_has_no_address(cfg):
    home = page("<p>Welcome to Biz.</p><a href='/contact-us'>Contact</a><a href='/about/'>About</a><a href='https://other.example/contact'>x</a><a href='/blog'>b</a>")
    net = Net({"https://biz.example/": home, "https://biz.example/contact-us": page("<p>Write to <a href='mailto:desk@biz.example'>us</a></p>")})
    c = run(net, cfg)
    assert c.email == "desk@biz.example" and c.email_origin == "published" and c.url == "https://biz.example/"
    assert "https://other.example/contact" not in net.calls and "https://biz.example/blog" not in net.calls
    withmail = Net({"https://biz.example/": page("<a href='mailto:a@biz.example'>m</a><a href='/contact'>c</a>")})
    run(withmail, cfg)
    assert "https://biz.example/contact" not in withmail.calls


def test_contact_reading_has_a_cap_and_an_off_switch(cfg):
    home = page("<a href='/contact'>c</a><a href='/about'>a</a><a href='/about-us'>a</a>")
    net = Net({"https://biz.example/": home})
    run(net, cfg)
    assert sorted(c for c in net.calls if "robots" not in c and c != "https://biz.example/") == ["https://biz.example/about", "https://biz.example/contact"]
    off = Net({"https://biz.example/": home})
    cfg["budget"]["max_extra_pages_per_site"] = 0
    run(off, cfg)
    assert [c for c in off.calls if "robots" not in c] == ["https://biz.example/"]


def test_contact_links_must_keep_scheme_host_port_and_redirects_are_ignored(cfg):
    home = page("<a href='http://biz.example/contact'>a</a><a href='https://biz.example:8443/about'>b</a><a href='/contact'>c</a>")
    class Redirecting(Net):
        def __call__(self, url, headers, timeout):
            st, h, b = super().__call__(url, headers, timeout)
            return (st, {**h, "X-Final-Url": "https://agency.example/x"}, b) if url.endswith("/contact") and "robots" not in url else (st, h, b)
    net = Redirecting({"https://biz.example/": home, "https://biz.example/contact": page("<a href='mailto:sales@biz.example'>m</a>")})
    c = run(net, cfg)
    assert c.email == "" and not [u for u in net.calls if u.startswith("http://") or ":8443" in u]
    own = Net({"https://biz.example/": page("<a href='/contact'>c</a>"), "https://biz.example/contact": page("<a href='mailto:desk@biz.example'>m</a><a href='mailto:x@agency.example'>m</a>")})
    c = run(own, cfg)
    assert c.email == "desk@biz.example" and c.email_page == "https://biz.example/contact"
    foreign = Net({"https://biz.example/": page("<a href='/contact'>c</a>"), "https://biz.example/contact": page("<p>Site by Acme <a href='mailto:hello@acme-agency.example'>m</a></p>")})
    assert run(foreign, cfg).email == ""                                              # a sub-page counts only for the site's own domain


def test_a_variant_that_answers_with_an_error_is_not_reported_as_dns(cfg):
    net = Net({"https://www.biz.example/robots.txt": (404, {}, b"")}, {"https://biz.example/robots.txt": DNS})
    try:
        run(net, cfg)
    except RuntimeError as e:
        assert "HTTP 404" in str(e)
