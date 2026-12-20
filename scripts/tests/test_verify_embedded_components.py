import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_embedded_components as verifier


class EmbeddedComponentsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.binary = self.root / "cloudd"
        self.binary.write_bytes(b"cloudd-test-elf")
        self.manifest = self.root / "components.json"
        self.sidecar = self.root / "cloudd.embedded-components.json"
        self.records = []
        for name, relative in verifier.EXPECTED.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = b"\x7fELF" + bytes([2, 1, 1]) + bytes(57) + name.encode("ascii")
            path.write_bytes(payload)
            self.records.append({
                "name": name,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size": len(payload),
            })
        self.manifest.write_text(json.dumps(self.records), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_and_verify_sidecar(self):
        verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)
        result = verifier.verify(self.root, self.binary, self.sidecar)
        self.assertEqual(result["schema"], 1)
        self.assertEqual(len(result["components"]), 3)

    def test_missing_component_fails_closed(self):
        (self.root / verifier.EXPECTED["cloudos-agents"]).unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)

    def test_changed_component_fails_closed(self):
        verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)
        (self.root / verifier.EXPECTED["cloudos-agentd"]).write_bytes(b"\x7fELF" + bytes([2, 1, 1]) + bytes(57) + b"changed")
        with self.assertRaisesRegex(ValueError, "changed|differs"):
            verifier.verify(self.root, self.binary, self.sidecar)

    def test_changed_cloudd_fails_closed(self):
        verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)
        self.binary.write_bytes(b"different cloudd")
        with self.assertRaisesRegex(ValueError, "cloudd binary"):
            verifier.verify(self.root, self.binary, self.sidecar)

    def test_incomplete_manifest_fails_closed(self):
        self.manifest.write_text(json.dumps(self.records[:2]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)

    def test_duplicate_component_fails_closed(self):
        self.manifest.write_text(json.dumps(self.records + [self.records[0]]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)

    def test_non_elf_component_fails_closed_even_with_matching_manifest(self):
        path = self.root / verifier.EXPECTED["cloudos-agents"]
        payload = b"not-elf" + bytes(64)
        path.write_bytes(payload)
        rows = json.loads(self.manifest.read_text(encoding="utf-8"))
        for row in rows:
            if row["name"] == "cloudos-agents":
                row["sha256"] = hashlib.sha256(payload).hexdigest()
                row["size"] = len(payload)
        self.manifest.write_text(json.dumps(rows), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ELF64"):
            verifier.write_sidecar(self.root, self.binary, self.manifest, self.sidecar)


if __name__ == "__main__":
    unittest.main()
