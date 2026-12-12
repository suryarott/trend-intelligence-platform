"""detect_trends' two matching steps, vectorised (they re-read every unclustered signal each run: 16,750 in the US on 12-12).
The answers must be the ones the original per-signal loops gave; those loops are kept here as the reference."""
import numpy as np

import app.worker  # noqa: F401  (loads the task modules in their usual order; detection imported alone is a circular import)
from app.tasks import detection

THRESHOLD = 0.80


def _signals(seed=7, n=400, topics=12, dim=384):
    """Unit vectors around a few topics, noisy enough that some sit near the threshold and some match nothing."""
    rng = np.random.default_rng(seed)
    centres = rng.normal(size=(topics, dim))
    picks = rng.integers(0, topics, size=n)
    noise = rng.uniform(0.3, 0.75, size=(n, 1))  # from tight to just past the threshold
    vectors = centres[picks] + noise * rng.normal(size=(n, dim)) * np.linalg.norm(centres[0]) / np.sqrt(dim)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return [v.astype(np.float32).tolist() for v in vectors]


def _reference_nearest(signals, centroids):
    out = []
    for s in signals:
        best, best_sim = None, -1.0
        for i, c in enumerate(centroids):
            sim = detection._cosine(s, c)
            if sim > best_sim:
                best, best_sim = i, sim
        out.append(best if best is not None and best_sim >= THRESHOLD else None)
    return out


def _reference_clusters(signals):
    clusters: list[list[int]] = []
    for i, s in enumerate(signals):
        for cluster in clusters:
            if detection._cosine(s, detection._mean_embedding([signals[j] for j in cluster])) >= THRESHOLD:
                cluster.append(i)
                break
        else:
            clusters.append([i])
    return clusters


def test_each_signal_goes_to_the_same_existing_trend_as_before():
    signals = _signals()
    topics = [c for c in _reference_clusters(signals) if len(c) > 1][:6]  # half the topics already have a trend
    centroids = [detection._mean_embedding([signals[i] for i in c]) for c in topics]
    expected = _reference_nearest(signals, centroids)
    assert sum(e is not None for e in expected) > 20 and expected.count(None) > 20  # the data tests both outcomes
    assert detection._nearest_trend(signals, centroids, THRESHOLD) == expected


def test_no_existing_trends_means_no_signal_is_attached():
    assert detection._nearest_trend(_signals(n=5), [], THRESHOLD) == [None] * 5


def test_leftover_signals_form_the_same_clusters_as_before():
    signals = _signals()
    expected = _reference_clusters(signals)
    assert 1 < sum(len(c) > 1 for c in expected) and sum(len(c) == 1 for c in expected) > 1  # real clusters and loners
    assert detection._greedy_clusters(signals, THRESHOLD) == expected


def test_a_zero_vector_matches_nothing():
    zero = [0.0] * 384
    one = _signals(n=1)[0]
    assert detection._nearest_trend([zero], [one], THRESHOLD) == [None]
    assert detection._greedy_clusters([zero, one], THRESHOLD) == [[0], [1]]
