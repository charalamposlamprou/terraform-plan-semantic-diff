import pytest
from conftest import output, plan, resource, update

from plan_diff.fields import ABSENT, UNKNOWN, Walker, join, leaf_name, path_text
from plan_diff.plan import PlanError, parse


def leaves(before, after, **masks):
    return [(x.path, x.before, x.after, x.hidden) for x in Walker().leaves(before, after, **masks)]


def test_paths_read_like_terraform_references():
    assert path_text(["ingress", 0, "cidr_blocks", 1]) == "ingress[0].cidr_blocks[1]"
    assert path_text(["tags", "kubernetes.io/role"]) == 'tags["kubernetes.io/role"]'
    assert join("", "tags") == "tags" and join("x", "has space") == 'x["has space"]'
    assert leaf_name("ingress[0].cidr_blocks[1]") == "cidr_blocks"
    assert leaf_name('tags["a.b"]') == "tags"


def test_nested_changes_become_leaf_rows():
    before = {"ingress": [{"cidr_blocks": ["10.0.0.0/8"], "from_port": 22}], "tags": {"a": "1"}}
    after = {"ingress": [{"cidr_blocks": ["10.0.0.0/8", "0.0.0.0/0"], "from_port": 22}], "tags": {}}
    assert leaves(before, after) == [
        ("ingress[0].cidr_blocks[1]", ABSENT, "0.0.0.0/0", False),
        ("tags.a", "1", ABSENT, False),
    ]


def test_null_and_empty_collections_produce_no_rows():
    assert leaves({"a": None, "b": []}, {"a": None, "b": None, "c": {}}) == []


def test_sensitive_leaves_are_hidden_on_both_sides_even_when_nested():
    rows = leaves(
        {"conn": {"user": "app", "password": "old"}},
        {"conn": {"user": "app", "password": "new"}},
        before_sensitive={"conn": {"password": True}},
        after_sensitive={"conn": {"password": True}},
    )
    assert rows == [("conn.password", "old", "new", True)]


def test_whole_sensitive_block_is_one_hidden_row():
    rows = leaves({"s": {"a": 1, "b": 2}}, {"s": {"a": 1, "b": 3}}, after_sensitive={"s": True})
    assert rows == [("s", {"a": 1, "b": 2}, {"a": 1, "b": 3}, True)]


def test_unchanged_sensitive_value_is_not_listed():
    assert leaves({"p": "x"}, {"p": "x"}, before_sensitive={"p": True}) == []


def test_unknown_values_are_marked_known_after_apply():
    rows = leaves({"id": "i-1", "ip": "1.2.3.4"}, {"id": "i-1"}, unknown={"ip": True})
    assert rows == [("ip", "1.2.3.4", UNKNOWN, False)]
    rows = leaves(None, {"name": "x"}, unknown={"arn": True, "tags": {"a": True}})
    assert [r[0] for r in rows] == ["name", "arn", "tags.a"]


def test_scalar_replaced_by_block_shows_both_sides():
    assert leaves({"x": "flat"}, {"x": {"k": "v"}}) == [
        ("x", "flat", ABSENT, False),
        ("x.k", ABSENT, "v", False),
    ]


def test_type_change_between_list_and_map_is_one_row():
    assert leaves({"x": [1]}, {"x": {"a": 1}}) == [("x", [1], {"a": 1}, False)]


def test_booleans_and_numbers_compare_strictly():
    assert leaves({"a": 1}, {"a": True}) == [("a", 1, True, False)]
    assert leaves({"a": 1}, {"a": 1}) == []


ACTION_CASES = [
    (["create"], {}, "create"),
    (["update"], {}, "update"),
    (["delete"], {}, "delete"),
    (["delete", "create"], {}, "replace"),
    (["create", "delete"], {}, "replace"),
    (["read"], {}, "read"),
    (["forget"], {}, "forget"),
    (["no-op"], {"previous_address": "aws_x.old"}, "move"),
    (["no-op"], {"importing": {"id": "i-1"}}, "import"),
]


@pytest.mark.parametrize("actions,extra,expected", ACTION_CASES)
def test_terraform_actions_map_to_review_actions(actions, extra, expected):
    result = parse(plan(resource("aws_x.y", actions, {"a": 1}, {"a": 2}, **extra)))
    assert [c.action for c in result.changes] == [expected]


def test_pure_no_ops_are_skipped():
    assert parse(plan(resource("aws_x.y", ["no-op"], {"a": 1}, {"a": 1}))).changes == []


def test_replace_order_and_forcing_fields_come_first():
    change = resource(
        "aws_instance.bastion",
        ["create", "delete"],
        {"ami": "a", "tags": {"x": "1"}, "id": "i-1"},
        {"ami": "b", "tags": {"x": "2"}},
        after_unknown={"id": True},
        replace_paths=[["ami"]],
    )
    (result,) = parse(plan(change)).changes
    assert result.order == "create-first"
    assert [(x.path, x.forced) for x in result.leaves] == [("ami", True), ("tags.x", False)]
    assert result.unknown == 1


def test_creates_count_unknown_values_without_listing_them():
    change = resource(
        "aws_iam_policy.ci",
        ["create"],
        None,
        {"name": "ci"},
        after_unknown={"arn": True, "id": True},
    )
    (result,) = parse(plan(change)).changes
    assert [x.path for x in result.leaves] == ["name"] and result.unknown == 2


def test_updates_list_unknown_values():
    change = update("aws_instance.a", {"ip": "1"}, {}, after_unknown={"ip": True})
    (result,) = parse(plan(change)).changes
    assert [(x.path, x.after) for x in result.leaves] == [("ip", UNKNOWN)]


def test_move_with_changes_is_an_update_and_counts_as_a_move():
    change = update("aws_x.new", {"a": 1}, {"a": 2}, previous_address="aws_x.old")
    result = parse(plan(change))
    assert result.changes[0].action == "update" and result.changes[0].moved_from == "aws_x.old"
    assert result.counts == {
        "add": 0,
        "change": 1,
        "destroy": 0,
        "replace": 0,
        "import": 0,
        "move": 1,
    }


def test_counts_follow_review_actions():
    result = parse(
        plan(
            resource("aws_x.a", ["create"], None, {}),
            resource("aws_x.b", ["delete"], {}, None),
            resource("aws_x.c", ["delete", "create"], {"a": 1}, {"a": 2}),
            resource("aws_x.d", ["no-op"], {}, {}, importing={"id": "d"}),
            resource("data.aws_x.e", ["read"], None, {}),
        )
    )
    assert result.counts == {
        "add": 1,
        "change": 0,
        "destroy": 1,
        "replace": 1,
        "import": 1,
        "move": 0,
    }


def test_deposed_objects_are_named():
    change = resource("aws_x.a", ["delete"], {"a": 1}, None, deposed="00abc")
    assert parse(plan(change)).changes[0].address == "aws_x.a (deposed)"


def test_drift_keeps_attributes_the_plan_reverts_and_drops_refresh_noise():
    drift = update(
        "aws_autoscaling_group.workers",
        {"tag": [{"key": "Name"}], "arn": "", "enabled_metrics": None, "time": "t1"},
        {
            "tag": [{"key": "Name"}, {"key": "owner"}],
            "arn": "x",
            "enabled_metrics": [],
            "time": "t2",
        },
    )
    revert = update(
        "aws_autoscaling_group.workers",
        {"tag": [{"key": "Name"}, {"key": "owner"}]},
        {"tag": [{"key": "Name"}]},
    )
    result = parse(plan(revert, drift=[drift]))
    assert [x.path for x in result.drift[0].leaves] == ["tag[1].key"]


def test_drift_on_relevant_attributes_and_deletions_is_kept():
    drift = [
        update("aws_vpc.main", {"cidr": "a", "noise": "1"}, {"cidr": "b", "noise": "2"}),
        resource("aws_eip.nat", ["delete"], {"id": "e"}, None),
        update("aws_eip.other", {"x": "1"}, {"x": "2"}),
    ]
    relevant = [{"resource": "aws_vpc.main", "attribute": ["cidr"]}]
    result = parse(plan(drift=drift, relevant_attributes=relevant))
    assert [(d.address, d.action) for d in result.drift] == [
        ("aws_vpc.main", "update"),
        ("aws_eip.nat", "delete"),
    ]
    assert [x.path for x in result.drift[0].leaves] == ["cidr"]


def test_outputs():
    outputs = {
        "ip": output(["update"], "1.1.1.1", None, unknown=True),
        "conn": output(["update"], "postgres://a", "postgres://b", sensitive=True),
        "same": output(["no-op"], "x", "x"),
        "gone": output(["delete"], None, None),
    }
    result = parse(plan(outputs=outputs))
    assert [(o.address, o.action) for o in result.outputs] == [
        ("ip", "update"),
        ("conn", "update"),
        ("gone", "delete"),
    ]
    assert result.outputs[1].leaves[0].hidden


def test_errored_flag():
    assert parse(plan(errored=True)).errored


@pytest.mark.parametrize(
    "doc",
    [
        [],
        {"resource_changes": []},
        plan(resource("aws_x.a", ["explode"], None, {})),
        plan({"address": "aws_x.a", "type": "aws_x"}),
        plan(errored="yes"),
    ],
)
def test_malformed_plans_are_rejected(doc):
    with pytest.raises(PlanError):
        parse(doc)
