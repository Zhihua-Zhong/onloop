"""The roadmap model (0.8.0, decision 0022): the checks a generated or hand-edited roadmap must pass, the dependency
order, the critical path, and which milestones are ready."""

from onloop import roadmap


def ms(*rows):
    out = []
    for mid, deps, owner, est in rows:
        out.append(
            {
                "id": mid,
                "title": f"result {mid}",
                "exit": [{"kind": "tests", "value": "python -m unittest"}],
                "depends_on": list(deps),
                "owner": owner,
                "estimate": est,
            }
        )
    return out


DEMO = ms(
    ("m1", [], "builder", {"o": 1, "m": 2, "p": 4}),
    ("m2", ["m1"], "builder", {"o": 1, "m": 1, "p": 3}),
    ("m3", [], "writer", {"o": 0.5, "m": 1, "p": 2}),
    ("m4", ["m2", "m3"], "reviewer", {"o": 1, "m": 2, "p": 2}),
)


def test_a_good_roadmap_has_no_problem():
    assert roadmap.validate(DEMO, {"builder", "writer", "reviewer"}) == []
    assert roadmap.validate(None) == []


def test_each_problem_is_a_plain_sentence():
    bad = ms(("m1", ["m9"], "builder", {"o": 3, "m": 2, "p": 1}), ("m1", [], "ghost", None))
    bad[1]["exit"] = [{"kind": "file", "value": "README.md"}]
    bad[0]["extra"] = 1
    problems = roadmap.validate(bad, {"builder"})
    assert (
        "milestone 1 has unknown key(s) extra; the keys are depends_on, estimate, exit, id, owner, title"
        in problems
    )
    assert "milestone m1: `estimate` must be hours {o, m, p} with 0 <= o <= m <= p" in problems
    assert "milestone m1: the id is used twice" in problems
    assert "milestone m1: needs a criterion other than `file` (tests, check or review)" in problems
    assert "milestone m1: `owner` must name a role of the project" in problems
    assert "milestone m1: depends on unknown milestone 'm9'" in problems
    assert roadmap.validate("x") == ["`roadmap` must be a list of milestones"]
    weird = ms(("m1", [], None, None))
    weird[0]["exit"] = [{"kind": "vibes", "value": "it feels done"}]
    assert roadmap.validate(weird) == [
        "milestone m1: exit kind 'vibes' is not one of tests, check, review, file"
    ]


def test_a_cycle_is_refused():
    cyc = ms(("m1", ["m2"], None, None), ("m2", ["m1"], None, None))
    assert roadmap.validate(cyc) == ["the milestones' dependencies form a cycle"]


def test_order_and_the_critical_path_over_what_is_left():
    assert roadmap.order(DEMO) == ["m1", "m2", "m3", "m4"]
    p = roadmap.critical_path(DEMO)
    assert p.ids == ["m1", "m2", "m4"] and p.expected_h == 5.3 and p.low_h <= p.expected_h <= p.high_h
    after = roadmap.critical_path(DEMO, closed={"m1", "m2"})
    assert after.ids == ["m3", "m4"]  # m3 (1.1 h) then m4 (1.8 h) is now the longest chain left
    assert roadmap.critical_path(DEMO, closed={"m1", "m2", "m3", "m4"}) is None


def test_ready_work_is_computed_outside_the_agents():
    # at the start: m1 (builder) and m3 (writer) can both go
    assert roadmap.ready(DEMO, closed=set()) == ["m1", "m3"]
    # line A waits on the person: line B still goes out in the same cycle (the weekend test's first principle)
    assert roadmap.ready(DEMO, closed=set(), blocked={"m1"}) == ["m3"]
    # an owner with a run in flight gets nothing more
    assert roadmap.ready(DEMO, closed={"m1"}, busy={"builder"}) == ["m3"]
    # one milestone per owner at a time
    two = ms(("a", [], "builder", None), ("b", [], "builder", None))
    assert roadmap.ready(two, closed=set()) == ["a"]
    # a parked milestone (sent, held by its reviewer or still being answered) does not hold its owner
    assert roadmap.ready(two, closed=set(), parked={"a"}) == ["b"]
    assert roadmap.ready(DEMO, closed={"m1", "m2", "m3"}) == ["m4"]
