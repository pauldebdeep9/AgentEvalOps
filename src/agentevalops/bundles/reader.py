"""BundleReader — load and validate a local result bundle from disk.

A bundle directory must contain the content files produced by ``BundleWriter``
plus a ``manifest.json`` written last.  ``BundleReader`` checks file presence,
parses each file, and returns a ``LoadedBundle`` dataclass.  Any structural
problem raises ``BundleError`` with a clear message; no content is silently
ignored.

Backward compatibility
----------------------
Bundles written before WBS 8 do not contain ``manifest.json``.  Pass
``strict=False`` to ``BundleReader`` to tolerate missing manifests (the
``manifest`` field on ``LoadedBundle`` will be ``None``).
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any, cast

from agentevalops.bundles.constants import (
    CONTROLS_FILENAME,
    END_STATES_FILENAME,
    MANIFEST_FILENAME,
    REQUIRED_BUNDLE_FILES,
    TEST_PLAN_FILENAME,
    TOOL_CALLS_FILENAME,
    peek_declared_format_version,
    required_files_for_version,
)
from agentevalops.bundles.serializers import LoadError, parse_json, read_text
from agentevalops.core.errors import BundleError

# Backward-compat alias used by tests that imported BUNDLE_FILES from writer.
BUNDLE_FILES = REQUIRED_BUNDLE_FILES


@dataclasses.dataclass
class LoadedBundle:
    """In-memory representation of a parsed result bundle.

    All JSON files are stored as plain Python structures so that the caller
    (e.g. ``LocalReplayVerifier``) can interrogate them without re-parsing.

    Fields
    ------
    bundle_path:
        Absolute path to the bundle directory that was read.
    metadata:
        Parsed contents of ``metadata.json`` (always a dict).
    config:
        Parsed contents of ``config.json`` (always a dict).
    traces:
        Parsed lines of ``traces.jsonl`` (list of dicts, one per event).
    evaluations:
        Parsed contents of ``evaluations.json`` (list).
    policy:
        Parsed contents of ``policy.json`` — a dict, or ``None`` when the
        bundle was written without a policy verdict.
    summary:
        Parsed contents of ``summary.json`` (always a dict).
    manifest:
        Parsed contents of ``manifest.json``, or ``None`` when the bundle was
        written before WBS 8 and strict mode is disabled.
    test_plan, controls:
        Parsed ``test_plan.json`` and ``controls.json``, or ``None`` when the
        bundle has no such file (docs/adr/0007 D15).
    tool_calls, end_states:
        Parsed lines of the 0.5 harness streams, or empty lists when the
        bundle predates them.
    """

    bundle_path: Path
    metadata: dict[str, Any]
    config: dict[str, Any]
    traces: list[dict[str, Any]]
    evaluations: list[Any]
    policy: dict[str, Any] | None
    summary: dict[str, Any]
    manifest: dict[str, Any] | None = None
    test_plan: dict[str, Any] | None = None
    controls: dict[str, Any] | None = None
    tool_calls: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    end_states: list[dict[str, Any]] = dataclasses.field(default_factory=list)


class BundleReader:
    """Read and validate a local result bundle directory.

    Parameters
    ----------
    bundle_path:
        Path to the bundle directory (created by ``BundleWriter``).
    strict:
        When ``True`` (default), ``manifest.json`` is required and a
        ``BundleError`` is raised if it is absent.  Set to ``False`` to
        tolerate pre-WBS-8 bundles that have no manifest.
    optional_files:
        When ``True`` (default), also load the files a bundle may or may not
        have -- the plan, the controls and the harness streams -- and raise
        on one that is malformed. ``validate_bundle`` passes ``False``: it
        checks those files itself, and a malformed one must not stop its
        cross-file checks (until R28 (b2) moves them onto this reader).

    Raises
    ------
    BundleError
        If the path is not a directory, if required files are missing, or
        if any file contains malformed content.
    """

    def __init__(
        self, bundle_path: Path, *, strict: bool = True, optional_files: bool = True
    ) -> None:
        self._path = bundle_path
        self._strict = strict
        self._optional_files = optional_files

    def read(self) -> LoadedBundle:
        """Parse and return the full bundle.  Raises ``BundleError`` on any
        structural problem.
        """
        self._validate_is_directory()
        self._validate_files_present()

        metadata = self._read_json_dict("metadata.json")
        config = self._read_json_dict("config.json")
        traces = self._read_jsonl("traces.jsonl")
        evaluations = self._read_json_list("evaluations.json")
        policy = self._read_json_dict_or_null("policy.json")
        summary = self._read_json_dict("summary.json")
        # report.md existence already confirmed by _validate_files_present;
        # its content is not parsed — structural presence is sufficient.

        manifest = self._read_manifest()

        optional: dict[str, Any] = {}
        if self._optional_files:
            optional = {
                "test_plan": self._read_optional_dict(TEST_PLAN_FILENAME),
                "controls": self._read_optional_dict(CONTROLS_FILENAME),
                "tool_calls": self._read_optional_jsonl(TOOL_CALLS_FILENAME),
                "end_states": self._read_optional_jsonl(END_STATES_FILENAME),
            }

        return LoadedBundle(
            bundle_path=self._path,
            metadata=metadata,
            config=config,
            traces=traces,
            evaluations=evaluations,
            policy=policy,
            summary=summary,
            manifest=manifest,
            **optional,
        )

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------

    def _validate_is_directory(self) -> None:
        if not self._path.exists():
            raise BundleError(
                f"Bundle path does not exist: {self._path}"
            )
        if not self._path.is_dir():
            raise BundleError(
                f"Bundle path is not a directory: {self._path}"
            )

    def _validate_files_present(self) -> None:
        # Which files count as "required" depends on the bundle's own
        # declared format version (peeked from manifest.json, best-effort,
        # never raising here) -- a "0.3" bundle is not missing anything by
        # lacking replay_command.txt; a "0.4" one is. See
        # bundles/constants.py's required_files_for_version.
        declared_version = peek_declared_format_version(self._path)
        required = required_files_for_version(declared_version)
        missing = [f for f in required if not (self._path / f).exists()]
        if missing:
            raise BundleError(
                f"Bundle '{self._path}' is missing required files: "
                + ", ".join(missing)
            )

    def _read_manifest(self) -> dict[str, Any] | None:
        """Return parsed manifest dict, or None / raise depending on strict."""
        path = self._path / MANIFEST_FILENAME
        if not path.exists():
            if self._strict:
                raise BundleError(
                    f"Bundle '{self._path}' is missing '{MANIFEST_FILENAME}'. "
                    "Use BundleReader(path, strict=False) for pre-WBS-8 bundles."
                )
            return None
        return self._read_json_dict(MANIFEST_FILENAME)

    # ------------------------------------------------------------------
    # Low-level parse helpers
    # ------------------------------------------------------------------

    def _read_optional_dict(self, filename: str) -> dict[str, Any] | None:
        if not (self._path / filename).exists():
            return None
        return self._read_json_dict(filename)

    def _read_optional_jsonl(self, filename: str) -> list[dict[str, Any]]:
        if not (self._path / filename).exists():
            return []
        return self._read_jsonl(filename)

    def _read_raw_json(self, filename: str) -> Any:
        """Return the parsed JSON value from *filename* (any type)."""
        path = self._path / filename
        try:
            text = read_text(path)
        except LoadError as exc:
            raise BundleError(str(exc)) from exc
        except OSError as exc:
            raise BundleError(
                f"Cannot read '{filename}': {exc}"
            ) from exc
        try:
            return parse_json(text, filename)
        except LoadError as exc:
            raise BundleError(str(exc)) from exc
        except json.JSONDecodeError as exc:
            raise BundleError(
                f"Invalid JSON in '{filename}': {exc}"
            ) from exc

    def _read_json_dict(self, filename: str) -> dict[str, Any]:
        raw = self._read_raw_json(filename)
        if not isinstance(raw, dict):
            raise BundleError(
                f"'{filename}' must contain a JSON object, "
                f"got {type(raw).__name__}"
            )
        return cast(dict[str, Any], raw)

    def _read_json_list(self, filename: str) -> list[Any]:
        raw = self._read_raw_json(filename)
        if not isinstance(raw, list):
            raise BundleError(
                f"'{filename}' must contain a JSON array, "
                f"got {type(raw).__name__}"
            )
        return raw  # narrowed to list[Any] by isinstance guard above

    def _read_json_dict_or_null(
        self, filename: str
    ) -> dict[str, Any] | None:
        """Return a dict, or ``None`` when the file contains JSON ``null``."""
        raw = self._read_raw_json(filename)
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise BundleError(
                f"'{filename}' must be a JSON object or null, "
                f"got {type(raw).__name__}"
            )
        return cast(dict[str, Any], raw)

    def _read_jsonl(self, filename: str) -> list[dict[str, Any]]:
        """Parse a newline-delimited JSON file; empty lines are skipped."""
        path = self._path / filename
        try:
            text = read_text(path)
        except LoadError as exc:
            raise BundleError(str(exc)) from exc
        except OSError as exc:
            raise BundleError(
                f"Cannot read '{filename}': {exc}"
            ) from exc

        results: list[dict[str, Any]] = []
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = parse_json(stripped, f"{filename} line {lineno}")
            except LoadError as exc:
                raise BundleError(str(exc)) from exc
            except json.JSONDecodeError as exc:
                raise BundleError(
                    f"Invalid JSON on line {lineno} of '{filename}': {exc}"
                ) from exc
            if not isinstance(obj, dict):
                raise BundleError(
                    f"Expected a JSON object on line {lineno} of "
                    f"'{filename}', got {type(obj).__name__}"
                )
            results.append(cast(dict[str, Any], obj))
        return results
