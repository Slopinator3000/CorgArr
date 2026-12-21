from corgarr.decision.engine import Candidate, plan
from corgarr.models import FormatProfile


def profile(cutoff="omnibus", upgrade=True):
    return FormatProfile(name="t", ranking=["issue", "tpb", "volume", "hardcover", "omnibus"], cutoff=cutoff, upgrade=upgrade)


def single(i):
    return Candidate("pack", f"i{i}", "issue", frozenset([i]), issue_id=i)


TPB = Candidate("pack", "tpb", "tpb", frozenset([1, 2, 3]), edition_id=1)
OMNI = Candidate("pack", "omni", "omnibus", frozenset([1, 2, 3, 4, 5, 6]), edition_id=2)


def refs(picked):
    return [c.ref for c in picked]


def test_grabs_single_issues_when_nothing_better_exists():
    cov = {i: -1 for i in range(1, 4)}
    assert sorted(refs(plan(profile(), {1, 2, 3}, cov, [single(1), single(2), single(3)]))) == ["i1", "i2", "i3"]


def test_best_format_first_skips_the_singles_it_contains():
    cov = {i: -1 for i in range(1, 7)}
    picked = plan(profile(), set(cov), cov, [single(i) for i in range(1, 7)] + [TPB, OMNI])
    assert refs(picked) == ["omni"]


def test_collected_edition_plus_singles_for_the_rest():
    cov = {i: -1 for i in range(1, 6)}
    picked = plan(profile(), set(cov), cov, [single(i) for i in range(1, 6)] + [TPB])
    assert refs(picked) == ["tpb", "i4", "i5"]


def test_upgrades_issues_on_disk_to_a_better_format():
    cov = {1: 0, 2: 0, 3: 0}
    assert refs(plan(profile(), {1, 2, 3}, cov, [TPB, single(1)])) == ["tpb"]
    assert cov == {1: 1, 2: 1, 3: 1}


def test_no_upgrade_when_profile_forbids_it():
    cov = {1: 0, 2: 0, 3: 0}
    assert plan(profile(upgrade=False), {1, 2, 3}, cov, [TPB]) == []


def test_missing_issue_is_grabbed_even_without_upgrades():
    cov = {1: 0, 2: 0, 3: -1}
    assert refs(plan(profile(upgrade=False), {1, 2, 3}, cov, [TPB])) == ["tpb"]


def test_stops_at_cutoff():
    cov = {1: 1, 2: 1, 3: 1}  # already tpb
    assert plan(profile(cutoff="tpb"), {1, 2, 3}, cov, [OMNI]) == []


def test_ignores_unmonitored_issues():
    cov = {i: -1 for i in range(1, 4)}
    assert refs(plan(profile(), {2}, cov, [single(1), single(2), single(3)])) == ["i2"]


def test_never_downgrades():
    cov = {1: 4, 2: 4, 3: 4}
    assert plan(profile(), {1, 2, 3}, cov, [TPB, single(1)]) == []
