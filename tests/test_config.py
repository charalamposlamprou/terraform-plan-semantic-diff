import pytest

from plan_diff.config import ConfigError, load


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def test_defaults_without_a_file(tmp_path):
    config = load(tmp_path / "missing.yaml")
    assert config.production == {"prod", "production"}
    assert (config.stateful, config.sensitive, config.ignore) == ((), (), ())
    assert config.is_production("PRODUCTION")


def test_reads_every_key(tmp_path):
    head = write(
        tmp_path,
        "head.yaml",
        "version: 1\nproductionEnvironments: [Live]\nstatefulTypes: [custom_*]\n"
        "sensitiveAttributes: [aws_ssm_parameter.value]\nignoreAddresses: [null_resource.*]\n",
    )
    config = load(head)
    assert config.production == {"live"}
    assert config.stateful == ("custom_*",)
    assert config.sensitive == ("aws_ssm_parameter.value",)
    assert config.ignore == ("null_resource.*",)


def test_base_and_head_combine_protective_lists(tmp_path):
    base = write(tmp_path, "base.yaml", "statefulTypes: [a_*]\nsensitiveAttributes: [x.y]\n")
    head = write(
        tmp_path,
        "head.yaml",
        "productionEnvironments: [live]\nstatefulTypes: [b_*]\nsensitiveAttributes: [z.w]\n",
    )
    config = load(head, base)
    # The base file keeps the default production labels, so the PR can only add to them.
    assert config.production == {"live", "prod", "production"}
    assert config.stateful == ("b_*", "a_*") and config.sensitive == ("z.w", "x.y")


def test_ignore_addresses_come_from_base_when_given(tmp_path):
    head = write(tmp_path, "head.yaml", "ignoreAddresses: [aws_s3_bucket.*]\n")
    assert load(head).ignore == ("aws_s3_bucket.*",)
    assert load(head, tmp_path / "no-base-file.yaml").ignore == ()
    base = write(tmp_path, "base.yaml", "ignoreAddresses: [null_resource.*]\n")
    assert load(head, base).ignore == ("null_resource.*",)


@pytest.mark.parametrize(
    "text",
    [
        "unknownKey: 1\n",
        "version: 2\n",
        "statefulTypes: aws_x\n",
        "statefulTypes: ['']\n",
        "- a\n- b\n",
        "ignoreAddresses: [1]\n",
    ],
)
def test_malformed_config_is_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load(write(tmp_path, "bad.yaml", text))
