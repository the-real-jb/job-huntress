from app.config.settings import Settings


def test_settings_load_without_any_api_key():
    s = Settings(_env_file=None)
    assert s.anthropic_api_key is None
    assert s.has_llm is False
    assert s.llm_provider == "anthropic"


def test_settings_reports_llm_available_when_key_present():
    s = Settings(_env_file=None, anthropic_api_key="sk-test")
    assert s.has_llm is True
