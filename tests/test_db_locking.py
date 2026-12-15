"""The panel request and its background domain check use two connections to one file. A write must wait for the other writer, and no code may write while a read cursor is still open."""
import threading
import time

from leadproof.db import Store


def test_writer_waits_for_a_busy_writer(tmp_path):
    p = tmp_path / "y.db"
    a, b = Store(p), Store(p)
    a.db.execute("CREATE TABLE t(k INTEGER)"); a.db.commit()
    a.db.execute("INSERT INTO t VALUES (1)")         # a holds the write lock
    err = []

    def write_b():
        try:
            b2 = Store(p)                              # connections are thread-bound
            b2.db.execute("INSERT INTO t VALUES (2)"); b2.db.commit()
        except Exception as e:                         # pragma: no cover
            err.append(e)
    th = threading.Thread(target=write_b)
    th.start()
    time.sleep(7)                                      # longer than sqlite's old 5 s default
    a.db.commit()
    th.join()
    assert not err and a.db.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2


def test_send_plan_reads_drafts_before_writing():
    import inspect
    from leadproof import send
    src = inspect.getsource(send.plan)
    assert "FROM drafts WHERE status='ready' ORDER BY created_at DESC\").fetchall()" in src


def test_ui_says_goodbye_on_ctrl_c(monkeypatch, capsys, tmp_path):
    from leadproof import cli, panel
    class Srv:
        server_address = ("127.0.0.1", 0)
        def serve_forever(self): raise KeyboardInterrupt
        def server_close(self): pass
    class St: token = "t"
    monkeypatch.setattr(panel, "serve", lambda *a, **k: (Srv(), St()))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    assert cli.main(["ui", "--no-open"]) == 0
    assert "Goodbye" in capsys.readouterr().out
