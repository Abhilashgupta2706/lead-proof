"""About tab (0.7.5): public credits from config, links must be https."""
import threading

from leadproof import panel
from test_send_ui_only import Client


def test_about_defaults_and_filtering(cfg, store):
    cfg["about"]["links"].append({"label": "bad", "url": "javascript:alert(1)"})
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, a = Client(srv, state).call("GET", "/api/about")
    finally:
        srv.shutdown(); srv.server_close()
    assert st == 200 and a["show"] and a["author"] == "Abhilash Gupta"
    assert all(x["url"].startswith("https://") for x in a["links"]) and len(a["links"]) == 3
    assert a["used"][0]["name"] == "Humanization Kit" and a["used"][0]["how"] and "version" in a["engine"]


def test_about_used_and_other_projects_and_bad_urls_dropped(cfg, store):
    cfg["about"]["projects"].append({"name": "x", "url": "http://insecure.example", "text": "t"})
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, a = Client(srv, state).call("GET", "/api/about")
    finally:
        srv.shutdown(); srv.server_close()
    assert a["used"][0]["url"].endswith("/humanization-kit") and a["used"][0]["install"]
    assert all(p["url"].startswith("https://") for p in a["projects"]) and len(a["projects"]) == 3 and a["bio"]
