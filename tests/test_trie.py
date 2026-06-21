from app.trie import Trie


def build():
    t = Trie(k=10)
    t.load([
        ("apple", 100),
        ("application", 90),
        ("apply", 80),
        ("app", 70),
        ("apricot", 5),
        ("banana", 200),
        ("band", 50),
    ])
    return t


def test_prefix_returns_only_matching_sorted_by_count():
    t = build()
    res = t.suggest("app")
    assert [q for q, _ in res] == ["apple", "application", "apply", "app"]


def test_limit_is_respected():
    t = build()
    assert len(t.suggest("a", limit=2)) == 2


def test_empty_prefix_returns_global_top():
    t = build()
    top = t.suggest("")
    assert top[0][0] == "banana"   # highest count overall


def test_missing_prefix_returns_empty():
    t = build()
    assert t.suggest("zzz") == []


def test_case_insensitive():
    t = build()
    assert t.suggest("APP") == t.suggest("app")


def test_update_promotes_query_into_topk():
    t = build()
    # apricot is far down; push it above the others under "ap"
    t.update("apricot", 999)
    assert t.suggest("ap")[0][0] == "apricot"


def test_ties_broken_alphabetically():
    t = Trie(k=10)
    t.load([("cat", 10), ("car", 10), ("can", 10)])
    assert [q for q, _ in t.suggest("ca")] == ["can", "car", "cat"]


def test_insert_of_new_query_appears():
    t = build()
    assert t.suggest("avocado") == []
    t.update("avocado", 1)
    assert t.suggest("avo")[0] == ("avocado", 1)
