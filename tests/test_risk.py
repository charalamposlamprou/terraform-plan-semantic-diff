import pytest
from conftest import plan, resource, update

from plan_diff.config import Config
from plan_diff.plan import parse
from plan_diff.risk import evaluate


def rules(*changes, env="staging", config=None, **extra):
    found = evaluate(parse(plan(*changes, **extra)), env, config or Config())
    return [(f.level, f.rule, f.address, f.leaf.path if f.leaf else "") for f in found]


def test_errored_plan_is_a_caution():
    assert rules(errored=True) == [("caution", "errored", "", "")]


@pytest.mark.parametrize(
    "address",
    [
        "aws_db_instance.main",
        "aws_s3_bucket.logs",
        "aws_kms_key.data",
        "aws_fsx_lustre_file_system.scratch",
        "google_sql_database_instance.main",
        "azurerm_storage_account.data",
        "module.data.aws_dynamodb_table.orders",
    ],
)
def test_destroying_stateful_resources_is_a_caution(address):
    assert rules(resource(address, ["delete"], {"id": "x"}, None)) == [
        ("caution", "stateful", address, "")
    ]


def test_replacing_stateful_names_the_forcing_field():
    change = resource(
        "aws_rds_cluster.main",
        ["delete", "create"],
        {"engine": "aurora-mysql"},
        {"engine": "aurora-postgresql"},
        replace_paths=[["engine"]],
    )
    assert rules(change) == [("caution", "stateful", "aws_rds_cluster.main", "engine")]


def test_config_extends_stateful_types():
    change = resource("custom_thing.a", ["delete"], {"id": "x"}, None)
    assert rules(change) == [("warning", "destroy", "custom_thing.a", "")]
    config = Config(stateful=("custom_*",))
    assert rules(change, config=config) == [("caution", "stateful", "custom_thing.a", "")]


def test_other_destroys_and_replaces_are_warnings():
    found = rules(
        resource("aws_instance.a", ["delete"], {"ami": "x"}, None),
        resource(
            "aws_instance.b",
            ["delete", "create"],
            {"ami": "x"},
            {"ami": "y"},
            replace_paths=[["ami"]],
        ),
    )
    assert found == [
        ("warning", "destroy", "aws_instance.a", ""),
        ("warning", "replace", "aws_instance.b", "ami"),
    ]


@pytest.mark.parametrize(
    "address",
    [
        "aws_iam_role.ci",
        "aws_iam_role_policy_attachment.ci",
        "google_project_iam_member.viewer",
        "azurerm_role_assignment.reader",
        "aws_s3_bucket_policy.logs",
        "aws_sqs_queue_policy.jobs",
        "aws_sns_topic_policy.alerts",
        "aws_kms_key_policy.data",
    ],
)
def test_iam_and_policy_resources(address):
    assert rules(resource(address, ["create"], None, {"name": "x"})) == [
        ("warning", "iam", address, "")
    ]


def test_policy_fields_on_other_resources():
    change = update(
        "aws_sqs_queue.jobs",
        {"policy": "{}", "name": "jobs"},
        {"policy": '{"Statement": []}', "name": "jobs"},
    )
    assert rules(change) == [("warning", "policy", "aws_sqs_queue.jobs", "policy")]
    nested = update(
        "aws_x.a", {"spec": [{"assume_role_policy": "a"}]}, {"spec": [{"assume_role_policy": "b"}]}
    )
    assert rules(nested) == [("warning", "policy", "aws_x.a", "spec[0].assume_role_policy")]


def test_destroyed_iam_resource_warns_once():
    found = rules(resource("aws_iam_role.ci", ["delete"], {"name": "ci"}, None))
    assert found == [("warning", "destroy", "aws_iam_role.ci", "")]


@pytest.mark.parametrize(
    "address,before,after,path",
    [
        (
            "aws_security_group.a",
            {"ingress": [{"cidr_blocks": ["10.0.0.0/8"]}]},
            {"ingress": [{"cidr_blocks": ["0.0.0.0/0"]}]},
            "ingress[0].cidr_blocks[0]",
        ),
        (
            "aws_security_group.a",
            {"ingress": [{"ipv6_cidr_blocks": []}]},
            {"ingress": [{"ipv6_cidr_blocks": ["::/0"]}]},
            "ingress[0].ipv6_cidr_blocks[0]",
        ),
        (
            "aws_security_group_rule.ssh",
            {"type": "ingress", "cidr_blocks": ["10.0.0.0/8"]},
            {"type": "ingress", "cidr_blocks": ["0.0.0.0/0"]},
            "cidr_blocks[0]",
        ),
        (
            "aws_vpc_security_group_ingress_rule.ssh",
            {"cidr_ipv4": "10.0.0.0/8"},
            {"cidr_ipv4": "0.0.0.0/0"},
            "cidr_ipv4",
        ),
        (
            "aws_network_acl_rule.ssh",
            {"egress": False, "rule_action": "allow", "cidr_block": "10.0.0.0/8"},
            {"egress": False, "rule_action": "allow", "cidr_block": "0.0.0.0/0"},
            "cidr_block",
        ),
        (
            "google_compute_firewall.ssh",
            {"direction": "INGRESS", "source_ranges": ["10.0.0.0/8"]},
            {"direction": "INGRESS", "source_ranges": ["0.0.0.0/0"]},
            "source_ranges[0]",
        ),
        (
            "azurerm_network_security_rule.ssh",
            {"direction": "Inbound", "source_address_prefix": "10.0.0.0/8"},
            {"direction": "Inbound", "source_address_prefix": "Internet"},
            "source_address_prefix",
        ),
        (
            "aws_db_instance.a",
            {"publicly_accessible": False},
            {"publicly_accessible": True},
            "publicly_accessible",
        ),
        (
            "aws_instance.a",
            {"associate_public_ip_address": False},
            {"associate_public_ip_address": True},
            "associate_public_ip_address",
        ),
        (
            "aws_s3_bucket_public_access_block.a",
            {"block_public_acls": True},
            {"block_public_acls": False},
            "block_public_acls",
        ),
        ("aws_s3_bucket_acl.a", {"acl": "private"}, {"acl": "public-read"}, "acl"),
        (
            "google_storage_bucket_iam_member.a",
            {"member": "user:a@example.com"},
            {"member": "allUsers"},
            "member",
        ),
    ],
)
def test_internet_exposure(address, before, after, path):
    found = [r for r in rules(update(address, before, after)) if r[1] == "exposure"]
    assert found == [("warning", "exposure", address, path)]


@pytest.mark.parametrize(
    "address,after",
    [
        ("aws_security_group.a", {"egress": [{"cidr_blocks": ["0.0.0.0/0"]}]}),
        ("aws_security_group_rule.out", {"type": "egress", "cidr_blocks": ["0.0.0.0/0"]}),
        ("aws_vpc_security_group_egress_rule.out", {"cidr_ipv4": "0.0.0.0/0"}),
        (
            "google_compute_firewall.out",
            {"direction": "EGRESS", "destination_ranges": ["0.0.0.0/0"]},
        ),
        ("aws_route.default", {"destination_cidr_block": "0.0.0.0/0"}),
        ("aws_route_table.public", {"route": [{"cidr_block": "0.0.0.0/0"}]}),
        ("aws_network_acl_rule.block", {"rule_action": "deny", "cidr_block": "0.0.0.0/0"}),
    ],
)
def test_outbound_rules_are_not_exposure(address, after):
    assert rules(resource(address, ["create"], None, after)) == []


@pytest.mark.parametrize(
    "field,before,after",
    [
        ("deletion_protection", True, False),
        ("deletion_protection_enabled", True, False),
        ("enable_deletion_protection", True, False),
        ("disable_api_termination", True, False),
        ("skip_final_snapshot", False, True),
        ("force_destroy", False, True),
        ("storage_encrypted", True, False),
        ("encrypted", True, False),
        ("enable_key_rotation", True, False),
        ("backup_retention_period", 7, 0),
    ],
)
def test_weakened_protection(field, before, after):
    found = rules(update("aws_x.a", {field: before}, {field: after}))
    assert found == [("warning", "protection", "aws_x.a", field)]


def test_versioning_and_recovery_off():
    versioning = update(
        "aws_s3_bucket_versioning.a",
        {"versioning_configuration": [{"status": "Enabled"}]},
        {"versioning_configuration": [{"status": "Suspended"}]},
    )
    recovery = update(
        "aws_dynamodb_table.a",
        {"point_in_time_recovery": [{"enabled": True}]},
        {"point_in_time_recovery": [{"enabled": False}]},
    )
    assert [r[1] for r in rules(versioning, recovery)] == ["protection", "protection"]


def test_protection_turned_on_or_set_on_create_is_quiet():
    assert (
        rules(update("aws_x.a", {"deletion_protection": False}, {"deletion_protection": True}))
        == []
    )
    assert rules(resource("aws_x.b", ["create"], None, {"skip_final_snapshot": True})) == []


CAPACITY = [
    ("desired_count", 6, 3),
    ("min_size", 3, 1),
    ("max_size", 10, 4),
    ("desired_capacity", 4, 2),
    ("allocated_storage", 100, 50),
]


@pytest.mark.parametrize("field,before,after", CAPACITY)
def test_capacity_drops_warn_in_production_only(field, before, after):
    change = update("aws_x.a", {field: before}, {field: after})
    assert rules(change, env="production") == [("warning", "capacity", "aws_x.a", field)]
    assert rules(change, env="staging") == []
    assert rules(update("aws_x.a", {field: after}, {field: before}), env="production") == []


def test_size_changes_warn_in_production_only():
    change = update(
        "aws_db_instance.a", {"instance_class": "db.r6g.large"}, {"instance_class": "db.r6g.xlarge"}
    )
    assert rules(change, env="Prod") == [("warning", "size", "aws_db_instance.a", "instance_class")]
    assert rules(change, env="qa") == []
    config = Config(production=frozenset({"live"}))
    assert rules(change, env="live", config=config)[0][1] == "size"


def test_drift_is_a_warning():
    drift = [resource("aws_eip.nat", ["delete"], {"id": "e"}, None)]
    assert rules(drift=drift) == [("warning", "drift", "aws_eip.nat", "")]


def test_ignore_addresses_silences_everything_but_errors():
    change = resource("aws_s3_bucket.scratch", ["delete"], {"id": "x"}, None)
    config = Config(ignore=("aws_s3_bucket.scratch*",))
    assert rules(change, config=config, errored=True) == [("caution", "errored", "", "")]


def test_reads_forgets_moves_and_imports_are_quiet():
    assert (
        rules(
            resource("data.aws_iam_policy_document.a", ["read"], None, {"json": "{}"}),
            resource("aws_iam_role.b", ["forget"], {"name": "b"}, None),
            resource("aws_iam_role.c", ["no-op"], {}, {}, previous_address="aws_iam_role.old"),
            resource("aws_iam_role.d", ["no-op"], {}, {}, importing={"id": "d"}),
        )
        == []
    )
