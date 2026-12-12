"""Withhold text fields of a committed JSON/JSONL file and restore the file byte for byte.

Some committed evaluation files carry excerpts of source documents whose redistribution basis
has not been confirmed (docs/governance/DATA_GOVERNANCE.md). Withholding replaces each selected
string value, in the serialised text itself, by a placeholder string that names the value's
sha256. Every other byte stays as it was, so:

* the withheld file is valid JSON/JSONL with the same structure, ids, labels and metadata;
* the withheld texts go to a separate local file that is never committed;
* restoring puts the original JSON tokens back and reproduces the original file exactly, which
  is checked against its pinned sha256. Historical hashes (manifests, ``parent`` fields,
  pinned inputs of later experiments) therefore stay valid.

The scanner works on the raw text: it tokenises JSON strings and tracks the key each value
belongs to (an array element belongs to the key of its array), so a value is withheld only in
the fields named, never where the same text happens to occur elsewhere.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

PLACEHOLDER_PREFIX = "withheld:sha256:"
_PLACEHOLDER = re.compile(r'"withheld:sha256:([0-9a-f]{64})"')


class WithheldTextError(ValueError):
    """Restoration or withholding could not be done exactly."""


@dataclass(frozen=True)
class Token:
    start: int  # offset of the opening quote in the raw text
    end: int  # offset after the closing quote
    value: str  # decoded string
    field: str | None  # key of the innermost object (or of the array's parent key)
    is_key: bool


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def string_tokens(raw: str) -> Iterator[Token]:
    """Every JSON string token of ``raw`` (one JSON document or JSON lines), with its field."""

    # Stack entries: ["object", current key] or ["array", key of the array].
    stack: list[list[Any]] = []
    i = 0
    n = len(raw)
    while i < n:
        char = raw[i]
        if char == '"':
            value, end = json.decoder.scanstring(raw, i + 1)  # type: ignore[attr-defined]
            j = end
            while j < n and raw[j] in " \t\r\n":
                j += 1
            in_object = bool(stack) and stack[-1][0] == "object"
            is_key = in_object and j < n and raw[j] == ":"
            if is_key:
                stack[-1][1] = value
                yield Token(i, end, value, value, True)
            else:
                field = stack[-1][1] if stack else None
                yield Token(i, end, value, field, False)
            i = end
            continue
        if char == "{":
            stack.append(["object", None])
        elif char == "[":
            parent = stack[-1][1] if stack else None
            stack.append(["array", parent])
        elif char in "}]":
            if not stack:
                raise WithheldTextError(f"unbalanced {char!r} at offset {i}")
            stack.pop()
        i += 1
    if stack:
        raise WithheldTextError("unterminated JSON structure")


def withhold(
    raw: str, fields: Sequence[str], keep: Callable[[str], bool] | None = None
) -> tuple[str, list[dict[str, Any]]]:
    """``raw`` with every string value of ``fields`` replaced by a placeholder, and the texts.

    ``keep(value)`` may exempt a value (for example a project-written refusal string). The
    returned texts are rows ``{"sha256", "chars", "raw"}`` in file order, where ``raw`` is the
    original JSON token (quotes and escapes included) so restoration is exact.
    """

    wanted = set(fields)
    out: list[str] = []
    texts: list[dict[str, Any]] = []
    last = 0
    for token in string_tokens(raw):
        if token.is_key or token.field not in wanted or token.value.startswith(PLACEHOLDER_PREFIX):
            continue
        if not token.value or (keep is not None and keep(token.value)):
            continue
        digest = sha256_text(token.value)
        out.append(raw[last : token.start])
        out.append(f'"{PLACEHOLDER_PREFIX}{digest}"')
        last = token.end
        texts.append(
            {
                "sha256": digest,
                "chars": len(token.value),
                "raw": raw[token.start : token.end],
            }
        )
    out.append(raw[last:])
    return "".join(out), texts


def restore(withheld_raw: str, texts: Sequence[dict[str, Any]], expected_sha256: str) -> str:
    """Put the withheld tokens back; the result must hash to ``expected_sha256``."""

    by_hash: dict[str, str] = {}
    for row in texts:
        token = str(row["raw"])
        if sha256_text(json.loads(token)) != row["sha256"]:
            raise WithheldTextError(f"withheld text does not match its hash {row['sha256'][:12]}")
        by_hash[str(row["sha256"])] = token
    missing = sorted({m.group(1) for m in _PLACEHOLDER.finditer(withheld_raw)} - set(by_hash))
    if missing:
        raise WithheldTextError(
            f"{len(missing)} withheld values have no text (first {missing[0][:12]}); "
            "supply the local texts file or restore from the pinned original"
        )
    restored = _PLACEHOLDER.sub(lambda m: by_hash[m.group(1)], withheld_raw)
    actual = hashlib.sha256(restored.encode("utf-8")).hexdigest()
    if actual != expected_sha256:
        raise WithheldTextError(
            f"restored file hashes to {actual[:12]}, expected {expected_sha256[:12]}"
        )
    return restored


RESTORE_HINT = (
    "restore the original locally with scripts/governance/withheld_text.py restore "
    "--texts-dir DIR --authorized-local-use (owner authorisation required; never automatic)"
)


def is_placeholder(value: object) -> bool:
    """``value`` is a withheld placeholder, not a text."""

    return isinstance(value, str) and value.startswith(PLACEHOLDER_PREFIX)


def reject_placeholders(values: Iterable[object], *, source: str, purpose: str) -> None:
    """Refuse to use withheld placeholders as real text (DG-R).

    A withheld view keeps ids, labels and metadata; its text fields hold
    ``withheld:sha256:<hex>``. A tool that needs the text itself (answers, evidence) must
    stop instead of treating the hash string as an answer.
    """

    found = sum(1 for value in values if is_placeholder(value))
    if found:
        raise WithheldTextError(
            f"{source}: {found} value(s) needed for {purpose} are withheld placeholders "
            f"({PLACEHOLDER_PREFIX}...). This is the public withheld view, not the original "
            f"text, and cannot be used for {purpose}; {RESTORE_HINT}"
        )


def withheld_values(raw: str) -> int:
    """Number of placeholders in a withheld file."""

    return len(_PLACEHOLDER.findall(raw))


def texts_to_jsonl(texts: Sequence[dict[str, Any]]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in texts)


def texts_from_jsonl(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


@dataclass(frozen=True)
class WithheldArtifact:
    """One committed file whose text fields are withheld, as listed in a registry."""

    name: str
    original_path: str
    original_sha256: str
    original_commit: str
    withheld_path: str
    withheld_sha256: str
    texts_path: str
    fields: tuple[str, ...]
    keep_sha256: frozenset[str]
    values_withheld: int

    @classmethod
    def from_json(cls, row: dict[str, Any]) -> WithheldArtifact:
        return cls(
            name=str(row["name"]),
            original_path=str(row["original_path"]),
            original_sha256=str(row["original_sha256"]),
            original_commit=str(row["original_commit"]),
            withheld_path=str(row["withheld_path"]),
            withheld_sha256=str(row["withheld_sha256"]),
            texts_path=str(row["texts_path"]),
            fields=tuple(row["fields"]),
            keep_sha256=frozenset(row.get("keep_sha256") or ()),
            values_withheld=int(row["values_withheld"]),
        )

    def withhold(self, original_raw: str) -> tuple[str, list[dict[str, Any]]]:
        """Withheld text and texts of the original; both checked against the registry."""

        if sha256_text(original_raw) != self.original_sha256:
            raise WithheldTextError(f"{self.name}: original does not match its pinned sha256")
        withheld_raw, texts = withhold(
            original_raw,
            self.fields,
            keep=lambda value: sha256_text(value) in self.keep_sha256,
        )
        if len(texts) != self.values_withheld:
            raise WithheldTextError(
                f"{self.name}: {len(texts)} values withheld, registry says {self.values_withheld}"
            )
        if self.withheld_sha256 and sha256_text(withheld_raw) != self.withheld_sha256:
            raise WithheldTextError(f"{self.name}: withheld file differs from the registry")
        return withheld_raw, texts

    def restore(self, withheld_raw: str, texts: Sequence[dict[str, Any]]) -> str:
        if sha256_text(withheld_raw) != self.withheld_sha256:
            raise WithheldTextError(f"{self.name}: withheld file differs from the registry")
        return restore(withheld_raw, texts, self.original_sha256)


_SHA256 = re.compile(r"[0-9a-f]{64}")


def _repository_path(name: str, field: str, value: str) -> None:
    path = PurePosixPath(value)
    if (
        not value
        or "\\" in value
        or path.is_absolute()
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise WithheldTextError(f"registry entry {name}: {field} {value!r} is not a plain path")


def _checked_entry(artifact: WithheldArtifact) -> WithheldArtifact:
    """Structural checks every registry entry must pass before any tool uses it.

    Paths are plain repository-relative paths (no absolute path, ``..``, ``.`` or
    backslash), so no entry can direct a read or write outside the repository;
    hashes are full sha256 values, so no check can be skipped by leaving one
    empty; at least one field and one value are withheld, so a withheld file is
    never a verbatim copy of its original.
    """

    for field in ("original_path", "withheld_path", "texts_path"):
        _repository_path(artifact.name, field, getattr(artifact, field))
    if len({artifact.original_path, artifact.withheld_path, artifact.texts_path}) != 3:
        raise WithheldTextError(f"registry entry {artifact.name}: paths must be distinct")
    for field in ("original_sha256", "withheld_sha256"):
        if not _SHA256.fullmatch(getattr(artifact, field)):
            raise WithheldTextError(f"registry entry {artifact.name}: {field} is not a sha256")
    if not artifact.fields or artifact.values_withheld < 1:
        raise WithheldTextError(f"registry entry {artifact.name}: nothing is withheld")
    return artifact


def load_registry(text: str) -> list[WithheldArtifact]:
    payload = json.loads(text)
    return [_checked_entry(WithheldArtifact.from_json(row)) for row in payload["artifacts"]]


# --------------------------------------------------------------------------- #
# Controlled archive extraction (round 6). Every condition an archive read of
# unreleased text needs, in one place, so the CLI and any direct Python call are
# held to the same rules. Callers run :func:`require_archive_extract_allowed`
# before touching git, the original text or the output directory.

# Automation environments the archive operation never runs in. Presence is what
# counts: an empty string, "false" or "0" is still an automation environment,
# because a truthiness test on those values is exactly how a guard gets bypassed.
AUTOMATION_ENV_VARS = ("CI", "GITHUB_ACTIONS")
_FULL_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")

# Git settings for reading the local object store only. GIT_NO_LAZY_FETCH stops a
# partial clone from fetching a missing object; GIT_ALLOW_PROTOCOL=none disallows
# every transport and, unlike ``-c protocol.allow=never``, cannot be re-enabled by
# a ``protocol.<name>.allow`` entry in the user's or the repository's git config.
GIT_LOCAL_ONLY_ENV = {
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "none",
    "GIT_TERMINAL_PROMPT": "0",
    # Round 7: ``refs/replace`` must not make a pinned commit or blob name other content.
    "GIT_NO_REPLACE_OBJECTS": "1",
}
GIT_LOCAL_ONLY_CONFIG = ("-c", "protocol.allow=never")


def git_local_env(environ: Mapping[str, str]) -> dict[str, str]:
    """``environ`` for a local-only git read of the repository itself.

    Every inherited ``GIT_*`` variable is dropped, so GIT_DIR, GIT_OBJECT_DIRECTORY,
    GIT_ALTERNATE_OBJECT_DIRECTORIES, GIT_INDEX_FILE, GIT_CONFIG_* and the like cannot
    point the read at another repository or object store; then the local-only
    settings above are added.
    """

    env = {name: value for name, value in environ.items() if not name.startswith("GIT_")}
    env.update(GIT_LOCAL_ONLY_ENV)
    return env


def automation_markers(environ: Mapping[str, str]) -> list[str]:
    """The automation variables set in ``environ`` (whatever their value)."""

    return [name for name in AUTOMATION_ENV_VARS if name in environ]


def require_authorized_local_use(authorized_local_use: object, *, operation: str) -> None:
    """Only an explicit ``True`` counts as the operator's statement (not a truthy value)."""

    if authorized_local_use is not True:
        raise WithheldTextError(
            f"{operation} needs authorized_local_use=True (--authorized-local-use): the text "
            "has no confirmed redistribution basis and stays local; the flag records the "
            "operator's statement only and is not a legal clearance"
        )


def require_archive_extract_allowed(
    artifacts: Sequence[WithheldArtifact],
    *,
    commit: str,
    authorized_local_use: object,
    environ: Mapping[str, str],
    registered: Callable[[], Sequence[WithheldArtifact]],
) -> None:
    """Raise unless an archive extraction of ``artifacts`` at ``commit`` may run.

    Checked, in this order, before any read of original text or write:

    * the operator's explicit authorisation;
    * no CI or release automation (:data:`AUTOMATION_ENV_VARS`, by presence);
    * at least one artifact is selected, and ``commit`` is a full commit id;
    * ``registered()`` - the TRUSTED registry, verified against
      :data:`TRUSTED_REGISTRY` (round 7); it is only called once the checks
      above have passed, so a refused call runs no git at all;
    * every selected artifact is an entry of that registry, field for field;
    * ``commit`` equals every selected artifact's registered ``original_commit``.
    """

    require_authorized_local_use(authorized_local_use, operation="archive-extract")
    markers = automation_markers(environ)
    if markers:
        raise WithheldTextError(
            "archive-extract never runs under CI or release automation "
            f"({', '.join(markers)} is set)"
        )
    if not artifacts:
        raise WithheldTextError("archive-extract: no registered artifact selected")
    if not isinstance(commit, str) or not _FULL_COMMIT.fullmatch(commit):
        raise WithheldTextError("archive-extract needs the full registered commit id")
    trusted = registered()
    for artifact in artifacts:
        if artifact not in trusted:
            raise WithheldTextError(
                f"archive-extract: {getattr(artifact, 'name', artifact)!r} is not an entry of "
                "the trusted withheld registry"
            )
    for artifact in artifacts:
        if commit != artifact.original_commit:
            raise WithheldTextError(
                f"{artifact.name}: the commit must be the registered {artifact.original_commit}"
            )


DEFAULT_REGISTRY = "data/evaluation/v2/legacy_phase_j/withheld.json"


# --------------------------------------------------------------------------- #
# Trusted registry (round 7). The registry in the working tree is an ordinary,
# editable file, so it cannot be what authorises an archive read of unreleased
# text. The anchor below fixes the reviewed registry by commit, git blob id and
# content sha256. It is code: changing it is a reviewed change, and no caller,
# argument or environment variable can substitute another version. The archive
# operation reads the anchored blob from the local object store, checks both
# hashes, and refuses while the working-tree registry differs from it.
#
# Threat model: this keeps the normal tools from trusting a registry that was
# edited, extended or replaced (in the working tree or in a later commit). It is
# no protection against code that is itself modified, or against arbitrary
# Python run with the user's rights; nothing in this file claims that.


@dataclass(frozen=True)
class RegistryAnchor:
    path: str  # repository-relative path of the registry
    commit: str  # full id of the reviewed commit that holds it
    blob: str  # git object id of the registry file in that commit
    sha256: str  # sha256 of the registry bytes


TRUSTED_REGISTRY = RegistryAnchor(
    path=DEFAULT_REGISTRY,
    commit="d5ccb721914955791a8c75516a26f38e8340f26f",
    blob="b07403626d24b7c16d0cb2b7d7c9c455d09e3a8d",
    sha256="57048030d254b69731096bd81a3c7767da8575b77ae93dd0d20acaf696005356",
)


def git_blob_id(raw: bytes, *, length: int = 40) -> str:
    """The git object id of a blob with these bytes (SHA-1, or SHA-256 repositories)."""

    digest = hashlib.sha1 if length == 40 else hashlib.sha256
    return digest(b"blob %d\x00" % len(raw) + raw).hexdigest()


def trusted_registry_entries(raw: bytes, anchor: RegistryAnchor) -> list[WithheldArtifact]:
    """Parse ``raw`` as the trusted registry, after checking it is the anchored one."""

    if git_blob_id(raw, length=len(anchor.blob)) != anchor.blob:
        raise WithheldTextError("trusted registry: the blob does not hash to the anchored id")
    if hashlib.sha256(raw).hexdigest() != anchor.sha256:
        raise WithheldTextError("trusted registry: the content sha256 is not the anchored one")
    return load_registry(raw.decode("utf-8"))


def readable_source(
    path: Path, repo: Path, needed_fields: Sequence[str] = (), registry: str = DEFAULT_REGISTRY
) -> Path:
    """``path`` if it exists, else its committed withheld view when that is enough.

    Callers name the fields they read; the withheld view is used only if none of them is
    withheld, so a tool can never silently read a placeholder instead of the original text.
    """

    if path.exists():
        return path
    registry_path = repo / registry
    if registry_path.exists():
        for artifact in load_registry(registry_path.read_text(encoding="utf-8")):
            if (repo / artifact.original_path).resolve() != path.resolve():
                continue
            blocked = sorted(set(needed_fields) & set(artifact.fields))
            if blocked:
                raise WithheldTextError(
                    f"{artifact.original_path} is withheld and {blocked} are needed; "
                    f"{RESTORE_HINT}"
                )
            return repo / artifact.withheld_path
    return path
