import time

from app.batch_writer import BatchWriter


def test_repeated_queries_aggregate_into_one_write():
    flushed = []
    bw = BatchWriter(lambda b: flushed.append(b), max_size=1000, interval=999)
    for _ in range(50):
        bw.add("iphone")
    for _ in range(30):
        bw.add("ipad")
    bw.flush()
    assert flushed == [{"iphone": 50, "ipad": 30}]   # 80 searches -> 1 write of 2 rows


def test_write_reduction_metric():
    bw = BatchWriter(lambda b: None, max_size=1000, interval=999)
    for _ in range(100):
        bw.add("same")
    bw.flush()
    s = bw.stats()
    assert s["submissions"] == 100
    assert s["rows_written"] == 1
    assert s["write_reduction"] == 0.99


def test_flush_on_max_size():
    flushed = []
    bw = BatchWriter(lambda b: flushed.append(b), max_size=3, interval=999)
    bw.add("a"); bw.add("b")
    assert flushed == []          # under the size threshold
    bw.add("c")                   # 3rd distinct query -> auto flush
    assert len(flushed) == 1
    assert set(flushed[0]) == {"a", "b", "c"}


def test_pending_reflects_buffer():
    bw = BatchWriter(lambda b: None, max_size=1000, interval=999)
    bw.add("x"); bw.add("x"); bw.add("x")
    assert bw.pending("x") == 3
    bw.flush()
    assert bw.pending("x") == 0


def test_background_timer_flushes(monkeypatch):
    flushed = []
    bw = BatchWriter(lambda b: flushed.append(b), max_size=1000, interval=0.05)
    bw.start()
    bw.add("q")
    time.sleep(0.15)
    bw.stop()
    assert flushed and flushed[0] == {"q": 1}


def test_stop_drains_remaining_buffer():
    flushed = []
    bw = BatchWriter(lambda b: flushed.append(b), max_size=1000, interval=999)
    bw.add("leftover")
    bw.stop()                     # graceful shutdown must flush
    assert flushed == [{"leftover": 1}]
