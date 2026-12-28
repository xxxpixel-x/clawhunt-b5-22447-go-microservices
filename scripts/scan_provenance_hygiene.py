#!/usr/bin/env python3
"""
Static Provenance, PII, Credential, Binary & Offline-Dependency Hygiene Scanner
for FieldOps Hub Benchmark (Problem #22447).

Exits 0 iff 0 findings across the entire repository.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

SECRET_PATTERNS = [
    ("clawhunt_key", re.compile(r"\bcph_[A-Za-z0-9_\-]{8,}\b")),
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]

PII_PATTERNS = [
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("us_ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("us_phone", re.compile(r"\b(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")),
]

FORBIDDEN_RUNTIME_PATHS = [
    "workspace/var",
    "workspace/bin",
]

FORBIDDEN_SUFFIXES = (
    ".snapshot.json",
    ".wal.jsonl",
    ".sqlite",
    ".db",
    ".pid",
    ".exe",
    ".so",
    ".dylib",
)

TEXT_EXTENSIONS = {
    ".go", ".mod", ".sum", ".json", ".md", ".yaml", ".yml", ".sh",
    ".py", ".html", ".css", ".js", ".patch", ".txt", "",
}


def is_binary_file(path: Path) -> bool:
    try:
        chunk = path.read_bytes()[:4096]
    except OSError:
        return False
    if b"\x00" in chunk:
        return True
    if chunk.startswith(b"\x7fELF") or chunk.startswith(b"\xca\xfe\xba\xbe") or chunk.startswith(b"MZ"):
        return True
    return False


def scan_repo(root: Path) -> list[str]:
    findings: list[str] = []

    # 1. Check required provenance & licensing file
    prov_path = root / "RIGHTS_AND_PROVENANCE.md"
    if not prov_path.exists():
        findings.append("MISSING_FILE: RIGHTS_AND_PROVENANCE.md not found")
    else:
        prov_text = prov_path.read_text(encoding="utf-8", errors="replace")
        for kw, label in [
            ("MIT License", "MIT license text"),
            ("SPDX", "SPDX license inventory"),
            ("100% Original", "100% original creation statement"),
            ("AI/ML model training", "AI training grant"),
            ("evaluation", "AI evaluation grant"),
            ("derivative", "derivative modification grant"),
            ("Zero Personally Identifiable Information", "zero PII attestation"),
        ]:
            if kw.lower() not in prov_text.lower():
                findings.append(f"PROVENANCE_GAP: RIGHTS_AND_PROVENANCE.md missing {label} ({kw!r})")

    # 2. Check workspace/go.mod has zero external dependencies
    gomod = root / "workspace" / "go.mod"
    if not gomod.exists():
        findings.append("MISSING_FILE: workspace/go.mod not found")
    else:
        for idx, line in enumerate(gomod.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("require") or stripped.startswith("replace"):
                findings.append(f"EXTERNAL_DEP: workspace/go.mod:{idx}: unexpected directive {stripped!r}")

    # 3. Check forbidden runtime directories inside workspace/
    for rel in FORBIDDEN_RUNTIME_PATHS:
        p = root / rel
        if p.exists():
            findings.append(f"RUNTIME_RESIDUE: forbidden runtime directory present: {rel}")

    # 4. Walk all files
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", ".pytest_cache")]
        for fn in sorted(filenames):
            fpath = Path(dirpath) / fn
            rel_str = str(fpath.relative_to(root))

            if rel_str.startswith("reports/hygiene_report"):
                continue

            if fn.endswith(FORBIDDEN_SUFFIXES):
                findings.append(f"FORBIDDEN_ARTIFACT: {rel_str}")
                continue

            if is_binary_file(fpath):
                findings.append(f"BINARY_FILE: unexpected binary file {rel_str}")
                continue

            if fpath.suffix.lower() not in TEXT_EXTENSIONS:
                continue

            # Skip self pattern definitions
            if rel_str == "scripts/scan_provenance_hygiene.py":
                continue

            text = fpath.read_text(encoding="utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                for name, pat in SECRET_PATTERNS:
                    if pat.search(line):
                        findings.append(f"SECRET_MATCH[{name}]: {rel_str}:{idx}")
                for name, pat in PII_PATTERNS:
                    if pat.search(line):
                        findings.append(f"PII_MATCH[{name}]: {rel_str}:{idx}")

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Provenance & Hygiene Scanner for Problem #22447")
    default_root = Path(__file__).resolve().parent.parent
    parser.add_argument("--root", default=str(default_root), help="Repository root directory")
    parser.add_argument("--report", default="", help="Optional text report output path")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    findings = scan_repo(root)

    lines = [
        f"FieldOps Hub (#22447) Static Provenance & Hygiene Scan",
        f"Target Root: {root}",
        f"Findings Count: {len(findings)}",
        "Status: PASS (0 findings)" if not findings else "Status: FAIL",
    ]
    for f in findings:
        lines.append(f"  - {f}")
    output = "\n".join(lines) + "\n"

    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(output, encoding="utf-8")
    print(output, end="")
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
