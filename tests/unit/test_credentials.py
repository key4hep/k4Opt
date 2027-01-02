"""What looks like a credential, one sample of each kind, and ordinary text that does not."""

from __future__ import annotations

import pytest

from k4opt.credentials import credentials_named, names_credential, secrets_in

# made here, so that no file of the repository holds what a scanner takes for a secret
A = "a1B2c3D4" * 8
SECRETS = {
    "a private key": "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
    "an AWS access key": "AKIA" + "ABCDEFGHIJKLMNOP",
    "a GitHub token": "gh" + "p_" + A[:36],
    "a GitLab token": "gl" + "pat-" + A[:20],
    "a Slack token": "xo" + "xb-" + A[:12],
    "a Google API key": "AI" + "za" + A[:35],
    "an API key": "sk-" + "ant-" + A[:24],
    "a Hugging Face token": "hf" + "_" + A[:30],
    "a PyPI token": "py" + "pi-" + A[:50],
    "an EOS token": "zteos64:" + A[:24],
    "a bearer token (JWT)": "eyJ" + A[:12] + ".eyJ" + A[:12] + "." + A[:12],
    "a URL with a password": "https://someone:" + A[:10] + "@example.org/x",
    "a secret assigned in the open": "DB_PASSWORD=" + A[:12],
}
ORDINARY = [
    "geometry: compact/det_v1.xml, threshold: 70 keV",
    "tokenizer = load(path)",
    "password: ${DB_PASSWORD}",
    "https://example.org/some/path",
    "public_key: /home/someone/.ssh/id_ed25519.pub",
    "AKIA is an abbreviation",
]


@pytest.mark.parametrize(("what", "text"), SECRETS.items())
def test_each_kind_of_secret_is_found(what: str, text: str) -> None:
    found = secrets_in(f"before {text} after".encode())
    assert what in [kind for kind, _, _ in found]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_no_secret(text: str) -> None:
    assert secrets_in(text.encode()) == []


@pytest.mark.parametrize(
    ("name", "named"),
    [
        *((each, True) for each in ("DB_PASSWORD", "githubToken", "api_key", "client-secret")),
        *((each, False) for each in ("tokenizer", "candidate_key", "public_key", "radius")),
    ],
)
def test_a_name_that_names_a_credential(name: str, named: bool) -> None:
    assert names_credential(name) is named


@pytest.mark.parametrize(
    ("name", "named"),
    [
        *((each, True) for each in (".env", "a/.env.local", ".netrc", "id_rsa", "x.keytab")),
        *((each, False) for each in (".env.example", "environment.yaml", "keys.txt", "id.py")),
    ],
)
def test_a_file_whose_name_says_it_holds_credentials(name: str, named: bool) -> None:
    assert credentials_named(name) is named
