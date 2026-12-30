from dockproof.config import Settings


def test_legacy_settings_and_dockproof_precedence(monkeypatch, tmp_path):
    config = tmp_path / ".env"
    config.write_text("PR_AGENT_PREVIEW_TTL_MINUTES=20\n", encoding="utf-8")
    assert Settings(_env_file=config).preview_ttl_minutes == 20

    monkeypatch.setenv("PR_AGENT_PREVIEW_TTL_MINUTES", "30")
    assert Settings(_env_file=config).preview_ttl_minutes == 30

    monkeypatch.setenv("DOCKPROOF_PREVIEW_TTL_MINUTES", "40")
    assert Settings(_env_file=config).preview_ttl_minutes == 40
