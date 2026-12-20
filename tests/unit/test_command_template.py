import pytest

from v2v_experiment_manager.config.command_template import check_template, render_template

VALUES = {"run_id": "run-1", "scenario_id": "SCN-001", "seed": "42", "output_dir": "/out dir", "simulation_repository": "/sim"}


def test_render_substitutes_placeholders_without_shell_splitting():
    argv = render_template(
        ["./run", "-r", "{seed}", "--out={output_dir}", "--size", "{param:platoon_size}", "{param:flag}"],
        VALUES,
        {"platoon_size": 4, "flag": True},
    )
    assert argv == ("./run", "-r", "42", "--out=/out dir", "--size", "4", "true")


@pytest.mark.parametrize(
    "template, message",
    [(["{nope}"], "unknown placeholder"), (["{param}"], "needs a name"), (["{seed"], "malformed"), (["{seed:x}"], "unknown")],
)
def test_invalid_templates(template, message):
    with pytest.raises(ValueError, match=message):
        check_template(template)


def test_missing_or_non_scalar_parameter():
    with pytest.raises(ValueError, match="undefined parameter 'size'"):
        render_template(["{param:size}"], VALUES, {})
    with pytest.raises(ValueError, match="not a scalar"):
        render_template(["{param:size}"], VALUES, {"size": [1, 2]})
