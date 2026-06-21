from app.trending import TrendingTracker


class FakeClock:
    def __init__(self, t=10_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def make(window=3600, buckets=60, half_life=900, weight=1.0):
    clk = FakeClock()
    return TrendingTracker(window, buckets, half_life, weight, clock=clk), clk


def test_recent_count_tracks_searches():
    t, _ = make()
    for _ in range(5):
        t.record("iphone")
    assert t.recent_count("iphone") == 5


def test_score_decays_over_time():
    t, clk = make(half_life=900)
    for _ in range(20):
        t.record("iphone")
    fresh = t.recency_score("iphone")
    clk.advance(900)                      # one half-life later
    later = t.recency_score("iphone")
    assert later < fresh
    assert later == 0.0 or later < fresh   # strictly decayed


def test_falls_out_of_window():
    t, clk = make(window=600, buckets=10)  # 60s buckets, 10 buckets
    t.record("flash")
    clk.advance(601)                       # past the whole window
    assert t.recency_score("flash") == 0.0
    assert t.recent_count("flash") == 0


def test_single_spike_loses_to_sustained_activity():
    # same total volume; one in a single bucket, one spread across buckets.
    spike, clk1 = make()
    for _ in range(60):
        spike.record("spike")

    sustained, clk2 = make()
    for _ in range(60):
        sustained.record("steady")
        clk2.advance(60)                   # one search per bucket, 60 buckets
    # compare at the same notion of "now": both scored immediately after.
    assert sustained.recency_score("steady") > spike.recency_score("spike")


def test_volume_has_sublinear_payoff():
    # 100x the searches should NOT give 100x the score (sqrt damping).
    small, _ = make()
    for _ in range(10):
        small.record("a")
    big, _ = make()
    for _ in range(1000):
        big.record("a")
    ratio = big.recency_score("a") / small.recency_score("a")
    assert ratio < 20      # far below the 100x of raw volume


def test_top_orders_by_recency_score():
    t, _ = make()
    for _ in range(50):
        t.record("hot")
    for _ in range(5):
        t.record("warm")
    names = [r["query"] for r in t.top(5)]
    assert names[0] == "hot"
    assert "warm" in names
