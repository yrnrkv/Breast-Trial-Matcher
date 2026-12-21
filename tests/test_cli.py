from pathlib import Path

import pytest

from trial_matcher import cli
from trial_matcher.registry import RegistryError


@pytest.mark.parametrize("args", [[], ["--full", "--limit", "3"], ["--limit", "0"]])
def test_cli_requires_explicit_mode_and_positive_limit(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_cli_failure_has_nonzero_exit_code_and_no_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, tmp_path: Path
) -> None:
    def failure(client, *, cache_dir, limit):
        assert cache_dir == tmp_path
        assert limit is None
        raise RegistryError("Registry unavailable")

    monkeypatch.setattr(cli, "sync", failure)
    assert cli.main(["--full", "--cache-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "Ingestion failed: Registry unavailable\n"
