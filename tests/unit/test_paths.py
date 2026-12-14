"""paths.py: where each file of the state directory is."""

from __future__ import annotations

from pathlib import Path

from pauta.paths import Paths


def test_the_environment_shares_its_secrets_and_each_tenant_has_a_folder(tmp_path):
    one, two = Paths(tmp_path, 1), Paths(tmp_path, 2)
    assert two.folder == tmp_path / "t2" and two.folder.is_dir()
    shared = [tmp_path / n for n in ("session-key", "push-key", "meta-secret", "ig-secret")]
    for paths in (one, two):
        assert [paths.session_key, paths.push_key, paths.meta_secret, paths.ig_secret] == shared
    assert [two.onedrive_token, two.meta_token, two.ig_tokens, two.media, two.thumbs] == [
        tmp_path / "t2" / n
        for n in ("onedrive-token", "meta-token", "ig-tokens", "media", "thumbs")
    ]
    assert one.of("meta-token.300") == tmp_path / "t1" / "meta-token.300"
    assert one.of("push-key") == tmp_path / "push-key"


def test_the_state_directory_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PAUTA_STATE_DIR", raising=False)
    assert Paths.from_env().state == Path("state") and (tmp_path / "state" / "t1").is_dir()
    monkeypatch.setenv("PAUTA_STATE_DIR", str(tmp_path / "s"))
    assert Paths.from_env(3).folder == tmp_path / "s" / "t3"
