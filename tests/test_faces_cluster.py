import numpy as np

from io_assistant.faces.cluster import best_cluster, plan_merges, unit
from tests.faces_helpers import identity, sample


def _sums(*members):
    return np.array([np.sum(m, axis=0) for m in members])


def test_face_joins_nearest_cluster_over_threshold():
    a, b = identity(1), identity(2)
    sums = _sums([sample(a, 1), sample(a, 2)], [sample(b, 3)])
    cid, sim = best_cluster(sample(a, 9), [10, 20], sums, threshold=0.5)
    assert cid == 10 and sim > 0.5


def test_face_below_threshold_starts_new_cluster():
    sums = _sums([sample(identity(1), 1)])
    cid, _ = best_cluster(sample(identity(7), 2), [10], sums, threshold=0.5)
    assert cid is None


def test_excluded_cluster_is_skipped_even_if_nearest():
    a = identity(1)
    sums = _sums([sample(a, 1)], [sample(a, 2)])
    cid, _ = best_cluster(sample(a, 3), [10, 20], sums, threshold=0.4, excluded={10, 20})
    assert cid is None
    cid, _ = best_cluster(sample(a, 3), [10, 20], sums, threshold=0.4, excluded={10})
    assert cid == 20


def test_no_clusters_means_none():
    assert best_cluster(sample(identity(1), 1), [], np.zeros((0, 128)), threshold=0.5)[0] is None


def test_plan_merges_joins_same_person_not_others():
    a, b = identity(1), identity(2)
    sums = _sums([sample(a, 1), sample(a, 2)], [sample(a, 3)], [sample(b, 4), sample(b, 5)])
    plan = plan_merges([1, 2, 3], sums, [2, 1, 2], threshold=0.6)
    assert plan == [(1, 2)]                 # the bigger survives; b untouched


def test_plan_merges_respects_forbidden_pairs():
    a = identity(1)
    sums = _sums([sample(a, 1)], [sample(a, 2)])
    assert plan_merges([1, 2], sums, [1, 1], threshold=0.6, forbidden={frozenset((1, 2))}) == []


def test_unit_of_zero_is_zero():
    assert not unit(np.zeros(4)).any()
