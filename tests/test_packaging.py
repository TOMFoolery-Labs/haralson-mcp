"""Distribution: where credentials are read from, and the plugin and desktop
bundle manifests staying in step with the server they launch."""

import asyncio
import json
import os
import re
import subprocess
import sys
import tomllib

import server

REPO = __file__.rsplit("/tests/", 1)[0]


def _json(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return json.load(fh)


# --------------------------------------------------------------------------
# .env discovery
# --------------------------------------------------------------------------

def test_env_files_are_the_checkout_then_the_home_folder():
    assert server._env_files("/src/haralson", "/home/u", None) == [
        "/src/haralson/.env",
        "/home/u/.haralson/.env",
    ]


def test_explicit_env_file_replaces_the_defaults():
    assert server._env_files("/src/haralson", "/home/u", " /etc/haralson.env ") == ["/etc/haralson.env"]


def test_blank_explicit_env_file_is_ignored():
    assert len(server._env_files("/src/haralson", "/home/u", "  ")) == 2


def _credentials_seen(tmp_path, env):
    """Import a copy of the server installed outside any checkout, the way
    uvx, the plugin and the desktop bundle run it, and report what it read."""
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    with open(os.path.join(REPO, "src", "server.py"), encoding="utf-8") as src:
        (site / "server.py").write_text(src.read(), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys, server; sys.stderr.write(f'SEEN={server.ICLOUD_EMAIL}|{server.ICLOUD_APP_PASSWORD}\\n')"],
        capture_output=True,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": os.pathsep.join([str(site), *sys.path]), **env},
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout == b"", f"stdout polluted: {result.stdout!r}"
    return re.search(r"SEEN=(.*)", result.stderr.decode()).group(1)


def _home_with_env(tmp_path, text):
    home = tmp_path / "home"
    (home / ".haralson").mkdir(parents=True)
    (home / ".haralson" / ".env").write_text(text, encoding="utf-8")
    return str(home)


def test_installed_copy_reads_the_home_env_file(tmp_path):
    home = _home_with_env(tmp_path, "ICLOUD_EMAIL=home@icloud.com\nICLOUD_APP_PASSWORD=from-home\n")
    assert _credentials_seen(tmp_path, {"HOME": home}) == "home@icloud.com|from-home"


def test_real_environment_wins_over_the_home_env_file(tmp_path):
    home = _home_with_env(tmp_path, "ICLOUD_EMAIL=home@icloud.com\nICLOUD_APP_PASSWORD=from-home\n")
    seen = _credentials_seen(tmp_path, {"HOME": home, "ICLOUD_EMAIL": "client@icloud.com"})
    assert seen == "client@icloud.com|from-home"


def test_explicit_env_file_is_the_only_one_read(tmp_path):
    home = _home_with_env(tmp_path, "ICLOUD_EMAIL=home@icloud.com\nICLOUD_APP_PASSWORD=from-home\n")
    chosen = tmp_path / "chosen.env"
    chosen.write_text("ICLOUD_EMAIL=chosen@icloud.com\n", encoding="utf-8")
    seen = _credentials_seen(tmp_path, {"HOME": home, "HARALSON_ENV_FILE": str(chosen)})
    assert seen == "chosen@icloud.com|None"


# --------------------------------------------------------------------------
# Manifests: one version everywhere, and nothing describing a tool that
# does not exist
# --------------------------------------------------------------------------

def test_every_manifest_carries_the_server_version():
    with open(os.path.join(REPO, "pyproject.toml"), "rb") as fh:
        assert tomllib.load(fh)["project"]["version"] == server.SERVER_VERSION
    assert _json("plugin", ".claude-plugin", "plugin.json")["version"] == server.SERVER_VERSION
    assert _json("manifest.json")["version"] == server.SERVER_VERSION


def test_plugin_launches_the_tag_for_its_own_version():
    # Claude Code caches a plugin by its version, and uvx caches by ref. A
    # plugin that says 0.2.0 but launches another tag would run stale code.
    args = _json("plugin", ".claude-plugin", "plugin.json")["mcpServers"]["haralson"]["args"]
    assert f"git+https://github.com/TOMFoolery-Labs/haralson-mcp@v{server.SERVER_VERSION}" in args


def test_plugin_carries_no_credentials():
    launch = _json("plugin", ".claude-plugin", "plugin.json")["mcpServers"]["haralson"]
    assert "env" not in launch, "credentials come from ~/.haralson/.env, not the plugin"


def test_marketplace_entry_matches_the_plugin_name():
    plugin = _json("plugin", ".claude-plugin", "plugin.json")
    entries = _json(".claude-plugin", "marketplace.json")["plugins"]
    assert [entry["name"] for entry in entries] == [plugin["name"]]
    # The plugin has a folder of its own so installing it copies one manifest,
    # not the whole repository, into the user's plugin cache.
    assert entries[0]["source"] == "./plugin"


def test_bundle_lists_exactly_the_registered_tools():
    registered = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    listed = [tool["name"] for tool in _json("manifest.json")["tools"]]
    assert len(listed) == len(set(listed))
    assert set(listed) == registered


def test_bundle_keeps_backups_out_of_its_own_folder():
    # Unpacked, the bundle looks like a checkout (src/server.py under a root),
    # so the default would be backups/ inside a folder the host replaces on
    # every update.
    env = _json("manifest.json")["server"]["mcp_config"]["env"]
    assert env["HARALSON_BACKUP_DIR"] == "${HOME}/.haralson/backups"


def test_bundle_asks_for_every_setting_it_passes_on():
    manifest = _json("manifest.json")
    used = set(re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(manifest["server"])))
    assert used == set(manifest["user_config"])
    assert manifest["user_config"]["icloud_app_password"]["sensitive"] is True
