"""Download cloud ciphertext, decrypt locally, and test restoration into an isolated database."""

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    os.umask(0o077)
    spec = importlib.util.spec_from_file_location(
        "offsite", ROOT / "scripts/offsite-backup.py"
    )
    offsite = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(offsite)
    report = json.loads((ROOT / "data/operations/offsite-backup.json").read_text())
    assert report["success"]
    target, options = offsite.connection()
    with tempfile.TemporaryDirectory(
        prefix="recovery-", dir=ROOT / "data/backups"
    ) as tmp:
        folder = Path(tmp)
        cipher, package = folder / "backup.age", folder / "backup.tar"
        subprocess.run(
            ["scp", *options, target + ":" + report["remote_path"], str(cipher)],
            check=True,
            timeout=240,
        )
        assert offsite.digest(cipher) == report["sha256"], (
            "Downloaded ciphertext checksum mismatch"
        )
        subprocess.run(
            [
                str(offsite.AGE),
                "--decrypt",
                "-i",
                str(ROOT / "data/credentials/backup-recovery.agekey"),
                "-o",
                str(package),
                str(cipher),
            ],
            check=True,
            timeout=180,
        )
        with tarfile.open(package) as tar:
            names = {"manifest.json", "database.dump", "originals.tar.gz"}
            assert len(tar.getmembers()) == 3 and set(tar.getnames()) == names
            for item in tar.getmembers():
                assert item.isfile()
                with (
                    (folder / item.name).open("wb") as output,
                    tar.extractfile(item) as source,
                ):
                    import shutil

                    shutil.copyfileobj(source, output)
        result = subprocess.run(
            [
                str(ROOT / "backend/.venv/bin/python"),
                str(ROOT / "scripts/verify-backup.py"),
                str(folder),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=360,
        )
        checked = json.loads(result.stdout.strip().splitlines()[-1])
        checked.update(
            {
                "downloaded_from_cloud": True,
                "encrypted_backup": report["ciphertext"],
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "recovery_key_offline_copy": "pending",
            }
        )
        path = ROOT / "artifacts/domain-pending/offsite-restore.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(checked, indent=2) + "\n")
        print(json.dumps(checked))


if __name__ == "__main__":
    main()
