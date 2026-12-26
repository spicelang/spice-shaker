#!/usr/bin/env python3
"""
End-to-end test of 'sync' and 'update': what is in spice_packages/ has to follow spice.lock, also when the lock file was
changed by something else than Shaker (a pull or a branch switch). Runs a built Spice Shaker against a local stand-in for
the registry, so it needs no network.

Usage: python3 test/sync_test.py [path to spice-shaker]
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

EXE_NAME = "spice-shaker.exe" if sys.platform == "win32" else "spice-shaker"
DEFAULT_EXE = Path(__file__).resolve().parent.parent / "build" / EXE_NAME

published = ["1.0.0"]  # Versions of the package 'demo'
downloads = []  # Versions that were downloaded


def archive(version: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        content = f"// demo {version}\n".encode()
        info = tarfile.TarInfo(f"demo-{version}/src/main.spice")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class Registry(BaseHTTPRequestHandler):
    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if parts == ["api", "v1", "packages", "demo"]:
            package = {key: "" for key in ["description", "repository", "homepage", "license", "maintainer"]}
            package.update(name="demo", tags=[], latestVersion=published[-1], downloads=0)
            versions = [{"version": v, "publishedAt": "2026-01-01", "prerelease": False, "dependencies": {}}
                        for v in reversed(published)]
            self.answer(json.dumps({"package": package, "versions": versions}).encode())
        elif parts[-1] == "download" and parts[-2] in published:
            downloads.append(parts[-2])
            self.answer(archive(parts[-2]))
        else:
            self.send_error(404)

    def answer(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def check(condition: bool, message: str):
    if not condition:
        sys.exit(f"FAILED: {message}")


def main() -> int:
    exe = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_EXE
    server = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(os.environ, SPICE_RACK_URL=f"http://127.0.0.1:{server.server_port}")

    with tempfile.TemporaryDirectory() as temp:
        project = Path(temp) / "project"
        local = Path(temp) / "local"
        project.mkdir()
        (local / "src").mkdir(parents=True)
        (local / "spice.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n')
        (local / "src" / "main.spice").write_text("// demo local\n")
        manifest = project / "spice.toml"
        lock = project / "spice.lock"
        installed = project / "spice_packages" / "demo" / "src" / "main.spice"

        def write_manifest(dependency: str):
            manifest.write_text(f'[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\ndemo = {dependency}\n')

        def run(*args: str, fails: str = "") -> str:
            result = subprocess.run([str(exe), *args], cwd=project, env=env, capture_output=True, text=True, timeout=120)
            output = result.stdout + result.stderr
            if fails:
                check(result.returncode != 0 and fails in output, f"{args} did not fail with '{fails}':\n{output}")
            else:
                check(result.returncode == 0, f"{args} failed:\n{output}")
            return output

        def expect(content: str, step: str):
            actual = installed.read_text().strip()
            check(actual == f"// demo {content}", f"{step}: expected demo {content}, found '{actual}'")

        def snapshot():
            return manifest.read_text(), lock.read_text()

        def restore(state):
            manifest.write_text(state[0])
            lock.write_text(state[1])

        write_manifest('"*"')
        run("sync")
        expect("1.0.0", "first install")
        first = snapshot()

        published.append("2.0.0")
        run("update")
        expect("2.0.0", "update")
        second = snapshot()

        restore(first)
        run("sync")
        expect("1.0.0", "lock file went back to an older version")

        restore(second)
        run("sync")
        expect("2.0.0", "lock file went forward to a newer version")

        count = len(downloads)
        run("sync")
        check(len(downloads) == count, "an up to date package was downloaded again")

        write_manifest('{ path = "../local" }')
        run("sync")
        expect("local", "switch to a path dependency")
        linked = snapshot()

        restore(first)
        run("sync")
        expect("1.0.0", "lock file went from a path to a registry dependency")

        restore(linked)
        run("sync")
        expect("local", "lock file went from a registry to a path dependency")
        check((local / "src" / "main.spice").is_file(), "the target of the path dependency was removed")

        # sync --locked installs what is locked, and fails without touching anything if the lock file does not fit
        restore(first)
        shutil.rmtree(project / "spice_packages")
        run("sync", "--locked")
        expect("1.0.0", "locked install")
        check(snapshot() == first, "a locked sync changed the lock file")

        def expect_outdated(dependencies: str, reason: str):
            restore(first)
            manifest.write_text(f'[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\n{dependencies}')
            count = len(downloads)
            run("sync", "--locked", fails=reason)
            check(lock.read_text() == first[1], f"{reason}: the lock file was changed")
            check(len(downloads) == count, f"{reason}: a package was downloaded")
            expect("1.0.0", reason)

        expect_outdated('demo = "^2.0.0"\n', "demo@2.0.0 is not locked")
        expect_outdated('demo = { path = "../local" }\n', "demo -> ../local is not locked")
        expect_outdated('demo = { github = "owner/demo" }\n', "is not locked")
        expect_outdated("", "demo is not needed anymore")

        restore(first)
        lock.unlink()
        run("sync", "--locked", fails="is not locked")
        check(not lock.exists(), "a locked sync created a lock file")

        # A path package that gained a dependency
        restore(linked)
        run("sync")
        (local / "spice.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n\n[dependencies]\nother = { github = "owner/other" }\n')
        run("sync", "--locked", fails="other@HEAD (github:owner/other) is not locked")
        check(lock.read_text() == linked[1], "a locked sync recorded a new dependency")

    server.shutdown()
    print("All sync tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
