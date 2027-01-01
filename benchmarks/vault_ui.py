"""Exercise one-time vault receipts with a disposable local Git repository."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

import ui


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=here.parent)
    parser.add_argument("--output", type=Path, default=here.parent / "dist/benchmark-vault")
    parser.add_argument("--browser", type=Path)
    args = parser.parse_args()
    output, source = args.output.resolve(), args.source.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(source / "scripts"))
    with tempfile.TemporaryDirectory(prefix="vault-fixture-", dir=output) as temp:
        env = ui.environment(Path(temp))
        node_env = {**env, **{key: os.environ[key] for key in ("NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH") if key in os.environ}}
        with patch.dict(os.environ, env, clear=True):
            import vault

            home = Path(env["HOME"])
            remote = home / "remote.git"
            subprocess.run([sys.executable, "-B", source / "bin/umem", "init"], cwd=home, check=True,
                           stdout=subprocess.DEVNULL, timeout=30)
            subprocess.run(["git", "init", "--bare", str(remote)], cwd=home, check=True, capture_output=True)
            vault.Vault().configure(str(remote), str(home / "encrypted"))
            with ui.manager(source, output, env, "web") as web, ui.manager(source, output, env, "desktop") as desktop:
                subprocess.run([shutil.which("node") or "node", here / "vault_ui.cjs", web, desktop,
                                str(args.browser or "")], env=node_env, cwd=home, check=True,
                               capture_output=False, timeout=150)
            for name in ("web.log", "desktop.log"):
                if b"test-vault-synthetic" in (output / name).read_bytes():
                    raise RuntimeError("Sensitive test data in server log")
    result = {"passed": True, "logs_clean": True}
    (output / "vault.json").write_text(json.dumps(result) + "\n", encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
