import pytest

from main.security.destination_policy import DestinationPolicy
from main.security.url_validator import validate_url


@pytest.fixture
def policy(monkeypatch):
    monkeypatch.setenv("URL_READER_MODE", "public_https")
    monkeypatch.setenv("URL_READER_DENY_CIDRS", "93.184.216.0/24,2606:2800::/32")
    return DestinationPolicy.from_env()


def test_default_closed_and_exact_hostnames(monkeypatch):
    monkeypatch.delenv("URL_READER_MODE", raising=False)
    with pytest.raises(ValueError, match="destination_denied"):
        validate_url("https://example.org", DestinationPolicy.from_env())
    monkeypatch.setenv("URL_READER_MODE", "allowlist")
    monkeypatch.setenv("URL_READER_ALLOWED_HOSTS", "Bücher.example, EXAMPLE.ORG")
    policy = DestinationPolicy.from_env()
    url = validate_url("https://BÜCHER.example:443/doc?id=4#top", policy)
    assert str(url) == "https://xn--bcher-kva.example/doc?id=4"
    assert str(validate_url("../intro", policy, base=url)) == "https://xn--bcher-kva.example/intro"
    for other in ("other.example.org", "example.org.other"):
        with pytest.raises(ValueError, match="destination_denied"):
            validate_url(f"https://{other}", policy)


@pytest.mark.parametrize("target", [
    "", "http://example.org", "ftp://example.org", "file:///doc",
    "https://example.org:", "https://example.org:444", "https://user:pw@example.org",
    "https://example.org%2f.other", "https://example.org/\rpath", "https://example.org/path%0d",
    "https://example.org\\another", "https://localhost", "https://host.docker.internal",
    "https://a.local", "https://127.0.0.1", "https://[::1]", "https://127.1", "https://2130706433",
    "https://example.org/?access_token=value", "https://example.org/?x-amz-signature=sensitive",
    "https://example.org/?%74oken=secret", "https://example.org/" + "a" * 2048,
])
def test_invalid_targets(policy, target):
    with pytest.raises(ValueError, match="^(invalid_url|destination_denied)$"):
        validate_url(target, policy)


@pytest.mark.parametrize("address", [
    "127.0.0.1", "0.0.0.0", "10.1.2.3", "172.19.1.1", "192.168.1.2", "169.254.169.254",
    "100.64.1.2", "198.18.0.1", "224.0.0.5", "192.0.2.1", "93.184.216.34",
    "::1", "::ffff:127.0.0.1", "fd00::1", "fe80::1", "ff00::1", "2002::1", "64:ff9b::1",
    "2606:2800:220:1:248:1893:25c8:1946",
])
def test_reject_nonpublic_and_explicitly_excluded(policy, address):
    with pytest.raises(ValueError, match="destination_denied"):
        policy.check_address(address)
