from app.queue import TaskQueue


def test_hidden_queue_idempotent(tmp_path):
    q = TaskQueue(str(tmp_path / "q.db"))
    q.enqueue("k1", {"v": 1})
    q.enqueue("k1", {"v": 2})  # idempotent duplicate
    q.enqueue("k2", {"v": 3})
    first = q.claim_next()
    assert first is not None and first["key"] == "k1"
    q.complete("k1")
    second = q.claim_next()
    assert second is not None and second["key"] == "k2"
    q.complete("k2")
    assert q.claim_next() is None
