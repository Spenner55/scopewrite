"""Stack preset tests."""

from scopewrite.presets import PRESETS, StackPreset


def test_presets_dict_has_expected_keys():
    assert "react-express-postgres" in PRESETS
    assert "django-postgres" in PRESETS


def test_react_express_postgres_preset():
    preset = PRESETS["react-express-postgres"]
    assert isinstance(preset, StackPreset)
    assert preset.id == "react-express-postgres"
    assert "React" in preset.name
    assert preset.database["engine"] == "PostgreSQL"
    assert "npm run lint" in preset.validation_commands
    assert preset.risk_rules["migrations"] == "ask_first"


def test_all_presets_have_required_fields():
    for pid, preset in PRESETS.items():
        assert preset.id == pid
        assert preset.name
        assert preset.description
        assert isinstance(preset.validation_commands, list)
        assert isinstance(preset.risk_rules, dict)
