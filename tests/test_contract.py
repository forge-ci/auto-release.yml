import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

from release_proof import load, measure, verify, render, check_workflow

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "examples/release.toml").read_text()
SHA = "a" * 40


class Contract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.policy = self.root / "release.toml"
        self.policy.write_text(SOURCE)
        self.rules = load(self.policy)

    def wheel(self, target="linux", size=10, version="1.0", member="tool"):
        platform = self.rules.targets[target].platform
        dest = self.root / target
        dest.mkdir(exist_ok=True)
        wheel = dest / f"example_tool-{version}-py3-none-{platform}.whl"
        with zipfile.ZipFile(wheel, "w") as z:
            z.writestr(member, b"x" * size)
            z.writestr(
                f"example_tool-{version}.dist-info/METADATA",
                f"Metadata-Version: 2.1\nName: example-tool\nVersion: {version}\n",
            )
            z.writestr(
                f"example_tool-{version}.dist-info/WHEEL",
                f"Wheel-Version: 1.0\nTag: py3-none-{platform}\n",
            )
        return wheel

    def test_policy_fails_closed(self):
        for old, new in [
            ("max_mib = 20", "max_mib = 100"),
            ("max_mib = 20", "max_mib = true"),
            ("max_mib", "max_mb"),
            ("windows-2025", "ubuntu-24.04"),
            ("schema = 1", "schema = 2"),
            ("pypi", "x' && false"),
            ("[targets.windows]", "[targets.publish]"),
        ]:
            with self.subTest(new):
                self.policy.write_text(SOURCE.replace(old, new))
                with self.assertRaises(ValueError):
                    load(self.policy)

    def test_oversize_archive_names_culprit(self):
        wheel = self.wheel(size=21 * 1024**2, member="bin/clud")
        with self.assertRaisesRegex(ValueError, "SIZE.*bin/clud"):
            measure(self.rules, "linux", wheel)

    def test_wrong_platform(self):
        with self.assertRaisesRegex(ValueError, "TAG"):
            measure(self.rules, "macos", self.wheel())

    def test_sidecar(self):
        with self.assertRaisesRegex(ValueError, "SYMBOL"):
            measure(self.rules, "linux", self.wheel(member="tool.pdb"))

    def test_no_evidence(self):
        with self.assertRaises(ValueError):
            verify(self.rules, self.root, SHA, "1.0")

    def test_workflow_locks_publication(self):
        text = render(self.rules, SHA)
        check_workflow(self.rules, SHA, text)
        plan = yaml.safe_load(text)
        jobs = plan["jobs"]
        self.assertIn("pull_request", plan["on"])
        self.assertEqual(set(jobs["verify"]["needs"]), set(self.rules.targets))
        self.assertEqual(jobs["pypi"]["needs"], "copy")
        self.assertEqual(jobs["pypi"]["permissions"], {"id-token": "write"})
        for name, job in jobs.items():
            if name != "pypi":
                self.assertNotIn("id-token", job.get("permissions", {}))
        for bad in [
            text.replace("windows-2025", "ubuntu-24.04"),
            text.replace("needs: verify", "needs: macos"),
            text.replace("id-token: write", "id-token: read"),
            text.replace("pull_request:", "pull_request_target:"),
        ]:
            with self.assertRaisesRegex(ValueError, "DRIFT"):
                check_workflow(self.rules, SHA, bad)

    def stage(self):
        import json

        for target in self.rules.targets:
            wheel = self.wheel(target)
            info = measure(self.rules, target, wheel)
            (wheel.parent / "proof.json").write_text(
                json.dumps({**info, "schema": 1, "commit": SHA})
            )
        self.policy.unlink()

    def test_exact_set_and_tag(self):
        self.stage()
        for sha, tag in [("b" * 40, "1.0"), (SHA, "2.0")]:
            with self.assertRaises(ValueError):
                verify(self.rules, self.root, sha, tag)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "stage"
            result = verify(self.rules, self.root, SHA, "v1.0", out)
            from release_proof.evidence import digest

            self.assertEqual(result, digest(out / "SHA256SUMS"))
            self.assertEqual(len(list(out.glob("*.whl"))), 3)
        self.wheel("macos", size=101)
        with self.assertRaisesRegex(ValueError, "PROOF"):
            verify(self.rules, self.root, SHA)

    def test_missing_proof(self):
        self.stage()
        (self.root / "windows/proof.json").unlink()
        with self.assertRaisesRegex(ValueError, "SET"):
            verify(self.rules, self.root, SHA)

    def test_reject_foreign_install(self):
        import json
        from unittest.mock import patch
        from release_proof import prove
        from packaging.utils import parse_wheel_filename

        wheel = self.wheel()
        with (
            patch(
                "release_proof.evidence.sys_tags", return_value=parse_wheel_filename(wheel.name)[-1]
            ),
            patch("release_proof.evidence.metadata.distribution") as dist,
        ):
            dist.return_value.read_text.return_value = json.dumps(
                {"archive_info": {"hashes": {"sha256": "old"}}}
            )
            with self.assertRaisesRegex(ValueError, "INSTALL"):
                prove(self.rules, "linux", wheel, SHA)
            expected = measure(self.rules, "linux", wheel)["sha256"]
            dist.return_value.read_text.return_value = json.dumps(
                {"archive_info": {"hashes": {"sha256": expected}}}
            )
            self.assertEqual(prove(self.rules, "linux", wheel, SHA)["commit"], SHA)

    def test_npm_last_and_no_rebuild(self):
        self.policy.write_text('npm = "@example/tool"\n' + SOURCE)
        jobs = yaml.safe_load(render(load(self.policy), SHA))["jobs"]
        self.assertEqual(jobs["npm"]["needs"], "pypi")
        self.assertEqual(jobs["promote"]["needs"], "npm")
        self.assertEqual(jobs["copy"]["needs"], ["verify", "github"])
        self.assertIn("gh release create", str(jobs["github"]))
        self.assertIn("gh release download", str(jobs["copy"]))
        self.assertIn("sha256sum --check", str(jobs["copy"]))
        for name in ("npm", "pypi"):
            self.assertEqual(jobs[name]["permissions"], {"id-token": "write"})
            self.assertNotIn("checkout", str(jobs[name]))
            self.assertNotIn("build_release", str(jobs[name]))
        for name in ("linux", "windows", "macos"):
            steps = str(jobs[name]["steps"])
            self.assertLess(steps.index("pip install --no-deps"), steps.index("smoke_release"))
            self.assertLess(steps.index("smoke_release"), steps.index("release-proof prove"))

    def test_fleet_rejects_second_publisher(self):
        from release_proof.fleet import audit

        directory = self.root / ".github/workflows"
        directory.mkdir(parents=True)
        # Use a temporary snapshot without writing a workflow into this repository.
        (directory / "auto-release.yml").write_text(render(self.rules, SHA))
        (self.root / "ci").mkdir()
        for hook in ("build_release.py", "smoke_release.py"):
            (self.root / "ci" / hook).write_text("pass")
        self.assertEqual(audit(self.root, SHA), [])
        (directory / "bypass.yml").write_text("run: npm publish")
        self.assertIn("BYPASS", audit(self.root, SHA)[0])

    def test_npm_asset_must_match_release(self):
        import io
        import json
        import tarfile

        self.policy.write_text('npm = "@example/tool"\n' + SOURCE)
        self.rules = load(self.policy)
        self.stage()
        folder = self.root / "pack"
        folder.mkdir()
        for version in ("1.1", "1.0"):
            data = json.dumps({"name": "@example/tool", "version": version}).encode()
            with tarfile.open(folder / "tool.tgz", "w:gz") as tar:
                info = tarfile.TarInfo("package/package.json")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            if version == "1.1":
                with self.assertRaisesRegex(ValueError, "NPM"):
                    verify(self.rules, self.root, SHA)
            else:
                self.assertEqual(len(verify(self.rules, self.root, SHA)), 64)

    def test_missing_native_lane_cannot_compile(self):
        self.policy.write_text(SOURCE.split("[targets.macos]")[0])
        with self.assertRaisesRegex(ValueError, "COVERAGE"):
            load(self.policy)

    def test_mixed_versions_and_stale_policy(self):
        from dataclasses import replace

        self.stage()
        with self.assertRaisesRegex(ValueError, "PROOF"):
            verify(replace(self.rules, digest="new"), self.root, SHA)
        import json

        (self.root / "macos" / next((self.root / "macos").glob("*.whl")).name).unlink()
        wheel = self.wheel("macos", version="2.0")
        info = measure(self.rules, "macos", wheel)
        (wheel.parent / "proof.json").write_text(json.dumps({**info, "schema": 1, "commit": SHA}))
        with self.assertRaisesRegex(ValueError, "VERSION"):
            verify(self.rules, self.root, SHA)

    def test_legacy_order_is_transitive_and_copy_must_follow_github(self):
        from release_proof.fleet import diagnose

        self.policy.write_text('npm = "example-tool"\n' + SOURCE)
        plan = yaml.safe_load(render(load(self.policy), SHA))
        self.assertEqual(diagnose(yaml.safe_dump(plan)), [])
        jobs = plan["jobs"]
        jobs["pypi"]["needs"] = "verify"
        jobs["npm"]["needs"] = "verify"
        jobs["github"]["needs"] = "pypi"
        codes = diagnose(yaml.safe_dump(plan))
        self.assertTrue(any("ORDER pypi" in x for x in codes))
        self.assertTrue(any("ORDER npm" in x for x in codes))
        self.assertTrue(any("COPY pypi" in x for x in codes))

    def test_incomplete_remote_snapshot_fails_closed(self):
        from release_proof.remote import check

        with self.assertRaisesRegex(ValueError, "FLEET"):
            check({"policy": {"text": "", "isTruncated": True}}, SHA)

    def test_over_budget_without_install(self):
        from release_proof.__main__ import main
        from contextlib import redirect_stderr
        from io import StringIO

        self.policy.write_text(SOURCE.replace("max_mib = 20", "max_mib = 1"))
        wheel = self.wheel(size=1024**2)
        output = StringIO()
        with redirect_stderr(output):
            result = main(
                [
                    "--policy",
                    str(self.policy),
                    "lint",
                    "--target",
                    "linux",
                    "--dist",
                    str(wheel.parent),
                ]
            )
        self.assertEqual(result, 1)
        self.assertIn("SIZE", output.getvalue())
        self.assertFalse((wheel.parent / "proof.json").exists())

    def test_gen_047_pr_and_queue_only_check_policy(self):
        self.policy.write_text('npm = "example-tool"\n' + SOURCE)
        plan = yaml.safe_load(render(load(self.policy), SHA))
        for event in ("pull_request", "merge_group", "workflow_dispatch", "schedule"):
            self.assertIn(event, plan["on"])
        jobs = plan["jobs"]
        self.assertNotIn("if", jobs["lint"])
        for name in ("pack", "linux", "windows", "macos"):
            self.assertEqual(jobs[name]["needs"], "lint")
            self.assertEqual(
                jobs[name]["if"],
                "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' || (github.event_name == 'push' && startsWith(github.ref, 'refs/tags/'))",
            )
        self.assertEqual(
            jobs["github"]["if"],
            "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/')",
        )
