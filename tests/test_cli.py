"""CLI smoke tests for wabakit."""

from click.testing import CliRunner

from wabakit.cli import main


def test_cli_doctor_and_signature_commands(tmp_path) -> None:
    runner = CliRunner()
    doc = runner.invoke(main, ["doctor"])
    assert doc.exit_code == 0
    assert "graph_api_version" in doc.output

    payload_file = tmp_path / "webhook.json"
    payload_file.write_bytes(b'{"object":"whatsapp_business_account","entry":[]}')

    sig_res = runner.invoke(
        main, ["sign-payload", str(payload_file), "--app-secret", "cli_secret"]
    )
    assert sig_res.exit_code == 0
    signature = sig_res.output.strip()
    assert signature.startswith("sha256=")

    ver_res = runner.invoke(
        main,
        ["verify-sig", str(payload_file), "--signature", signature, "--app-secret", "cli_secret"],
    )
    assert ver_res.exit_code == 0
    assert '"valid": true' in ver_res.output
