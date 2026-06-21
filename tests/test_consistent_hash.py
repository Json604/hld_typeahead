from app.cache.consistent_hash import HashRing
from app.cache.cluster import CacheCluster
from app.cache.node import _MISS


def test_routing_is_deterministic():
    ring = HashRing(["a", "b", "c"], vnodes=100)
    assert ring.get_node("iphone") == ring.get_node("iphone")


def test_empty_ring_returns_none():
    assert HashRing([]).get_node("x") is None


def test_distribution_is_roughly_even():
    ring = HashRing(["a", "b", "c", "d"], vnodes=200)
    counts = {n: 0 for n in ring.nodes}
    for i in range(40_000):
        counts[ring.get_node(f"key-{i}")] += 1
    share = [c / 40_000 for c in counts.values()]
    # ideal is 0.25 each; with 200 vnodes every node should stay within ~30%.
    assert max(share) < 0.25 * 1.3
    assert min(share) > 0.25 * 0.7


def test_adding_node_moves_only_a_small_fraction():
    keys = [f"key-{i}" for i in range(20_000)]
    ring = HashRing(["a", "b", "c", "d"], vnodes=200)
    before = {k: ring.get_node(k) for k in keys}
    ring.add_node("e")  # 4 -> 5 nodes
    moved = sum(1 for k in keys if before[k] != ring.get_node(k))
    frac = moved / len(keys)
    # naive hash%N would move ~80%; consistent hashing should move ~1/5 = 0.2.
    assert 0.10 < frac < 0.30


def test_removing_node_only_reassigns_its_own_keys():
    keys = [f"key-{i}" for i in range(20_000)]
    ring = HashRing(["a", "b", "c", "d"], vnodes=200)
    before = {k: ring.get_node(k) for k in keys}
    ring.remove_node("b")
    for k in keys:
        after = ring.get_node(k)
        if before[k] != "b":
            assert after == before[k]  # untouched keys keep their node


def test_cluster_get_set_roundtrip():
    c = CacheCluster(n_nodes=4, ttl=10)
    assert c.get("app") is _MISS
    c.set("app", ["application", "apple"])
    assert c.get("app") == ["application", "apple"]


def test_cluster_route_reports_node_and_hit():
    c = CacheCluster(n_nodes=4, ttl=10)
    r1 = c.route("phone")
    assert r1["node"] in c.nodes
    assert r1["hit"] is False
    c.set("phone", ["phones"])
    assert c.route("phone")["hit"] is True


def test_cluster_invalidate():
    c = CacheCluster(n_nodes=3, ttl=10)
    c.set("k", 1)
    c.invalidate("k")
    assert c.get("k") is _MISS


def test_ttl_expiry():
    c = CacheCluster(n_nodes=2, ttl=0.05)
    c.set("k", 1)
    import time
    time.sleep(0.08)
    assert c.get("k") is _MISS
