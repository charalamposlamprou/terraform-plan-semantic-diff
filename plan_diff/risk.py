"""Which planned changes need a careful look. Uses only the standard library."""

from dataclasses import dataclass
from fnmatch import fnmatchcase

from .fields import ABSENT, UNKNOWN, leaf_name

CAUTION, WARNING = "caution", "warning"
# Rule order is also the order of lines in the alert boxes.
RULES = (
    "errored",
    "stateful",
    "destroy",
    "replace",
    "exposure",
    "iam",
    "policy",
    "protection",
    "capacity",
    "size",
    "drift",
)
MAX_RISKS = 512

STATEFUL = (
    # AWS
    "aws_db_instance",
    "aws_rds_cluster",
    "aws_rds_global_cluster",
    "aws_docdb_cluster",
    "aws_neptune_cluster",
    "aws_redshift_cluster",
    "aws_dynamodb_table",
    "aws_dynamodb_global_table",
    "aws_s3_bucket",
    "aws_efs_file_system",
    "aws_fsx_*_file_system",
    "aws_ebs_volume",
    "aws_elasticache_cluster",
    "aws_elasticache_replication_group",
    "aws_elasticache_serverless_cache",
    "aws_memorydb_cluster",
    "aws_msk_cluster",
    "aws_msk_serverless_cluster",
    "aws_opensearch_domain",
    "aws_elasticsearch_domain",
    "aws_kms_key",
    "aws_secretsmanager_secret",
    "aws_ecr_repository",
    "aws_route53_zone",
    "aws_cloudwatch_log_group",
    "aws_backup_vault",
    # Google Cloud
    "google_sql_database_instance",
    "google_sql_database",
    "google_alloydb_cluster",
    "google_spanner_instance",
    "google_spanner_database",
    "google_bigtable_instance",
    "google_bigtable_table",
    "google_bigquery_dataset",
    "google_bigquery_table",
    "google_firestore_database",
    "google_storage_bucket",
    "google_filestore_instance",
    "google_compute_disk",
    "google_redis_instance",
    "google_kms_crypto_key",
    "google_kms_key_ring",
    "google_secret_manager_secret",
    "google_artifact_registry_repository",
    "google_dns_managed_zone",
    "google_logging_project_bucket_config",
    # Azure
    "azurerm_mssql_server",
    "azurerm_mssql_database",
    "azurerm_postgresql_server",
    "azurerm_postgresql_flexible_server",
    "azurerm_mysql_flexible_server",
    "azurerm_cosmosdb_account",
    "azurerm_storage_account",
    "azurerm_storage_container",
    "azurerm_managed_disk",
    "azurerm_redis_cache",
    "azurerm_key_vault",
    "azurerm_key_vault_key",
    "azurerm_key_vault_secret",
    "azurerm_container_registry",
    "azurerm_dns_zone",
    "azurerm_private_dns_zone",
    "azurerm_log_analytics_workspace",
)
IAM_TYPES = (
    "aws_iam_*",
    "*_iam_*",
    "azurerm_role_assignment",
    "azurerm_role_definition",
    "azurerm_key_vault_access_policy",
    "aws_lambda_permission",
    "*_policy",
    "*_policy_attachment",
)
POLICY_FIELD = ("policy", "*_policy", "policies", "*_policies")
OPEN_CIDRS = {"0.0.0.0/0", "::/0"}
# Azure network rules also accept these for "any source".
OPEN_ANY = {"*", "Internet", "Any"}
# Where a rule's allowed source lives. Destinations such as a default route are not exposure.
SOURCE_FIELDS = {
    "cidr_blocks",
    "ipv6_cidr_blocks",
    "cidr_block",
    "ipv6_cidr_block",
    "cidr_ipv4",
    "cidr_ipv6",
    "source_ranges",
    "source_address_prefix",
    "source_address_prefixes",
}
PUBLIC_FLAGS = {
    "publicly_accessible",
    "associate_public_ip_address",
    "map_public_ip_on_launch",
    "assign_public_ip",
    "public_network_access_enabled",
    "allow_nested_items_to_be_public",
}
PUBLIC_BLOCKS = {
    "block_public_acls",
    "block_public_policy",
    "ignore_public_acls",
    "restrict_public_buckets",
}
PUBLIC_ACLS = {"public-read", "public-read-write", "authenticated-read"}
PUBLIC_GRANTEES = {
    "allUsers",
    "allAuthenticatedUsers",
    "http://acs.amazonaws.com/groups/global/AllUsers",
    "http://acs.amazonaws.com/groups/global/AuthenticatedUsers",
}
# Field name → the value that switches its protection off.
PROTECTION_OFF = {
    "deletion_protection": False,
    "deletion_protection_enabled": False,
    "enable_deletion_protection": False,
    "termination_protection": False,
    "disable_api_termination": False,
    "skip_final_snapshot": True,
    "force_destroy": True,
    "storage_encrypted": False,
    "encrypted": False,
    "at_rest_encryption_enabled": False,
    "transit_encryption_enabled": False,
    "enable_key_rotation": False,
}
CAPACITY = {
    "desired_count",
    "desired_capacity",
    "desired_size",
    "min_size",
    "max_size",
    "min_capacity",
    "max_capacity",
    "allocated_storage",
    "max_allocated_storage",
    "num_cache_nodes",
    "num_node_groups",
    "replicas_per_node_group",
    "instance_count",
    "node_count",
    "min_node_count",
    "max_node_count",
    "read_capacity",
    "write_capacity",
    "replicas",
    "min_replicas",
    "max_replicas",
}
SIZE = {
    "instance_class",
    "instance_type",
    "instance_types",
    "node_type",
    "machine_type",
    "vm_size",
    "sku_name",
}


@dataclass(frozen=True)
class Finding:
    """A risk before redaction. analyze turns its leaf into display strings."""

    level: str
    rule: str
    address: str
    leaf: object = None
    extra: str = ""


def matches(name, globs):
    return any(fnmatchcase(name, glob) for glob in globs)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def outbound(change, path):
    # Egress rules, routes and deny rules carry 0.0.0.0/0 routinely.
    after = change.after if isinstance(change.after, dict) else {}
    return (
        "egress" in change.type
        or "route" in change.type
        or path.startswith(("egress", "route"))
        or str(after.get("rule_action", "")).lower() == "deny"
        or after.get("type") == "egress"
        or after.get("egress") is True
        or str(after.get("direction", "")).lower() in ("egress", "outbound")
    )


def exposure(change, leaf):
    name, after = leaf_name(leaf.path), leaf.after
    if leaf.hidden or after is ABSENT or after is UNKNOWN:
        return False
    if name in SOURCE_FIELDS and not outbound(change, leaf.path):
        open_values = OPEN_CIDRS | (OPEN_ANY if name.startswith("source_address") else set())
        return after in open_values
    if name in PUBLIC_FLAGS:
        return after is True
    if name in PUBLIC_BLOCKS:
        return after is False
    if name == "acl":
        return after in PUBLIC_ACLS
    return after in PUBLIC_GRANTEES


def protection(leaf):
    name, path = leaf_name(leaf.path), leaf.path
    before, after = leaf.before, leaf.after
    if name in PROTECTION_OFF:
        off = PROTECTION_OFF[name]
        return after is off and before is (not off)
    if name == "backup_retention_period":
        return number(before) and before > 0 and after == 0
    if "versioning" in path and name == "status":
        return before == "Enabled" and after in ("Suspended", "Disabled")
    if ("versioning" in path or "point_in_time_recovery" in path) and name == "enabled":
        return before is True and after is False
    return False


def capacity_drop(leaf):
    before, after = leaf.before, leaf.after
    return leaf_name(leaf.path) in CAPACITY and number(before) and number(after) and after < before


def resized(leaf):
    known = (ABSENT, UNKNOWN)
    return (
        leaf_name(leaf.path) in SIZE
        and leaf.before not in known
        and leaf.after not in known
        and not leaf.hidden
    )


def policy_field(leaf):
    return matches(leaf_name(leaf.path), POLICY_FIELD) and leaf.after is not ABSENT


def change_findings(change, production, stateful):
    address, action = change.address, change.action
    if action in ("read", "forget", "move", "import"):
        return []
    if action in ("delete", "replace"):
        forced = [leaf for leaf in change.leaves if leaf.forced]
        first = forced[0] if forced else None
        if matches(change.type, stateful):
            return [Finding(CAUTION, "stateful", address, first, action)] + (
                [] if action == "delete" else field_findings(change, production, False)
            )
        head = [Finding(WARNING, "destroy" if action == "delete" else "replace", address, first)]
        return head + ([] if action == "delete" else field_findings(change, production, False))
    iam = matches(change.type, IAM_TYPES)
    found = [Finding(WARNING, "iam", address, None, action)] if iam else []
    return found + field_findings(change, production, not iam)


def field_findings(change, production, policies):
    found, policy_seen = [], False
    for leaf in change.leaves:
        if exposure(change, leaf):
            found.append(Finding(WARNING, "exposure", change.address, leaf))
        if policies and not policy_seen and policy_field(leaf):
            policy_seen = True
            found.append(Finding(WARNING, "policy", change.address, leaf, change.action))
        if change.action == "update" and protection(leaf):
            found.append(Finding(WARNING, "protection", change.address, leaf))
        if production and capacity_drop(leaf):
            found.append(Finding(WARNING, "capacity", change.address, leaf))
        if production and change.action in ("update", "replace") and resized(leaf):
            found.append(Finding(WARNING, "size", change.address, leaf))
    return found


def drift_findings(drift):
    found = []
    for change in drift:
        first = change.leaves[0] if change.leaves and change.action == "update" else None
        more = max(0, len(change.leaves) - 1) if first else 0
        found.append(Finding(WARNING, "drift", change.address, first, f"{change.action}:{more}"))
    return found


def evaluate(plan, env, config):
    production = config.is_production(env)
    stateful = STATEFUL + config.stateful
    found = [Finding(CAUTION, "errored", "")] if plan.errored else []
    for change in plan.changes:
        if not matches(change.address, config.ignore):
            found.extend(change_findings(change, production, stateful))
    found.extend(d for d in drift_findings(plan.drift) if not matches(d.address, config.ignore))
    return found
