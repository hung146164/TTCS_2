from app.ratelimit import TokenBucket


def test_hidden_token_bucket():
    tb = TokenBucket(capacity=3, refill_per_sec=1.0)
    assert tb.allow(2, now=0.0) is True
    assert tb.allow(2, now=0.0) is False
    assert tb.allow(1, now=0.0) is True
    assert tb.allow(1, now=0.5) is False
    assert tb.allow(1, now=1.2) is True
    assert tb.allow(3, now=100.0) is True
    assert tb.allow(1, now=100.0) is False
