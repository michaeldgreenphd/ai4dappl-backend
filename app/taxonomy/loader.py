"""Read taxonomy seed files and load them into the database.

The taxonomy is data: one file per version in the taxonomy directory. A loaded
version cannot be edited; the loader compares file hashes and stops on a change.
"""

import hashlib
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.enums import TaxonomyStatus
from app.models import TaxonomyCategory, TaxonomyLayer, TaxonomyVersion

FILE_PATTERN = re.compile(r"^v(\d+(?:\.\d+)*)\.ya?ml$")


class TaxonomyError(ValueError):
    """A taxonomy file is invalid."""


class TaxonomyFileChangedError(TaxonomyError):
    """A file changed after its version was loaded."""


class DirectionSpec(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1)
    description: str = ""


class CategorySpec(BaseModel):
    code: str = Field(pattern=r"^[A-Z][0-9]+$")
    name: str = Field(min_length=1, max_length=120)
    definition: str = Field(min_length=1)
    good_practice: str = Field(min_length=1)
    example: str = Field(min_length=1)
    boundaries: str = ""
    severity: dict[int, str]
    takes_direction: bool = False
    directions: list[DirectionSpec] = []

    @field_validator("severity")
    @classmethod
    def _three_levels(cls, value: dict[int, str]) -> dict[int, str]:
        if sorted(value) != [1, 2, 3]:
            raise ValueError("severity must describe exactly the levels 1, 2 and 3")
        if any(not text.strip() for text in value.values()):
            raise ValueError("every severity level needs a description")
        return value

    @model_validator(mode="after")
    def _directions_match_flag(self) -> "CategorySpec":
        if self.takes_direction:
            if len(self.directions) < 2:
                raise ValueError(
                    f"{self.code} takes a direction, so it must list at least two directions"
                )
            codes = [d.code for d in self.directions]
            if len(set(codes)) != len(codes):
                raise ValueError(f"{self.code} lists a direction code twice")
        elif self.directions:
            raise ValueError(f"{self.code} lists directions but takes_direction is false")
        return self


class LayerSpec(BaseModel):
    code: str = Field(pattern=r"^[A-Z]$")
    name: str = Field(min_length=1)
    description: str = ""
    categories: list[CategorySpec] = Field(min_length=1)


class DesignNote(BaseModel):
    title: str
    text: str


class TaxonomySpec(BaseModel):
    version: str = Field(pattern=r"^\d+(\.\d+)*$")
    status: TaxonomyStatus = TaxonomyStatus.LIVE
    notes: str = ""
    design_notes: list[DesignNote] = []
    layers: list[LayerSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_codes(self) -> "TaxonomySpec":
        layer_codes = [layer.code for layer in self.layers]
        if len(set(layer_codes)) != len(layer_codes):
            raise ValueError("a layer code is used twice")
        seen: set[str] = set()
        for layer in self.layers:
            for category in layer.categories:
                if category.code in seen:
                    raise ValueError(f"category code {category.code} is used twice")
                if not category.code.startswith(layer.code):
                    raise ValueError(
                        f"category {category.code} is in layer {layer.code}; "
                        "its code must start with the layer code"
                    )
                seen.add(category.code)
        return self

    def categories(self) -> list[CategorySpec]:
        return [category for layer in self.layers for category in layer.categories]


def version_key(version: str) -> tuple[int, ...]:
    """Sort key: "0.10" comes after "0.9"."""
    return tuple(int(part) for part in version.split("."))


def next_version(version: str) -> str:
    """The version after this one: the last number goes up by one."""
    parts = list(version_key(version))
    parts[-1] += 1
    return ".".join(str(part) for part in parts)


def parse_taxonomy_text(text: str, source: str = "<text>") -> TaxonomySpec:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise TaxonomyError(f"{source}: not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise TaxonomyError(f"{source}: the file must contain a mapping")
    try:
        return TaxonomySpec.model_validate(raw)
    except ValueError as exc:
        raise TaxonomyError(f"{source}: {exc}") from exc


def parse_taxonomy_file(path: Path) -> TaxonomySpec:
    spec = parse_taxonomy_text(path.read_text(encoding="utf-8"), source=path.name)
    match = FILE_PATTERN.match(path.name)
    if match and match.group(1) != spec.version:
        raise TaxonomyError(
            f"{path.name}: the file name says version {match.group(1)} "
            f"but the file says version {spec.version}"
        )
    return spec


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def taxonomy_files(directory: Path) -> list[Path]:
    files = [p for p in directory.iterdir() if FILE_PATTERN.match(p.name)]
    return sorted(files, key=lambda p: version_key(FILE_PATTERN.match(p.name).group(1)))  # type: ignore[union-attr]


def insert_version(
    db: Session, spec: TaxonomySpec, *, status: str, source_hash: str | None
) -> TaxonomyVersion:
    """Write one version with its layers and categories. Does not commit."""
    version = TaxonomyVersion(
        version=spec.version,
        status=status,
        file_hash=source_hash,
        notes=spec.notes,
        design_notes=[note.model_dump() for note in spec.design_notes],
        published_at=utcnow() if status == TaxonomyStatus.LIVE else None,
    )
    db.add(version)
    for layer_position, layer_spec in enumerate(spec.layers):
        layer = TaxonomyLayer(
            version=version,
            code=layer_spec.code,
            name=layer_spec.name,
            description=layer_spec.description,
            position=layer_position,
        )
        db.add(layer)
        for position, cat in enumerate(layer_spec.categories):
            db.add(
                TaxonomyCategory(
                    version=version,
                    layer=layer,
                    code=cat.code,
                    name=cat.name,
                    definition=cat.definition,
                    good_practice=cat.good_practice,
                    example=cat.example,
                    boundaries=cat.boundaries,
                    severity_scale={str(level): text for level, text in cat.severity.items()},
                    has_direction=cat.takes_direction,
                    directions=[d.model_dump() for d in cat.directions],
                    position=position,
                )
            )
    db.flush()
    return version


def get_live_version(db: Session) -> TaxonomyVersion | None:
    return db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.status == TaxonomyStatus.LIVE))


def load_taxonomy_dir(db: Session, directory: Path) -> list[str]:
    """Load every version file that the database does not have yet.

    Returns the versions that were loaded. Raises TaxonomyFileChangedError when a
    file differs from the version that was loaded from it earlier.
    """
    loaded: list[str] = []
    for path in taxonomy_files(directory):
        spec = parse_taxonomy_file(path)
        digest = file_hash(path)
        existing = db.scalar(select(TaxonomyVersion).where(TaxonomyVersion.version == spec.version))
        if existing is not None:
            if existing.file_hash is not None and existing.file_hash != digest:
                raise TaxonomyFileChangedError(
                    f"{path.name} changed after version {spec.version} was loaded. "
                    "A loaded version cannot be edited. Copy the file to a new version "
                    f"(for example v{next_version(spec.version)}.yaml) and edit the copy."
                )
            continue

        live = get_live_version(db)
        if spec.status == TaxonomyStatus.LIVE:
            if live is None or version_key(spec.version) > version_key(live.version):
                if live is not None:
                    live.status = TaxonomyStatus.ARCHIVED
                    db.flush()
                status = TaxonomyStatus.LIVE
            else:
                status = TaxonomyStatus.ARCHIVED
        else:
            status = spec.status
        insert_version(db, spec, status=status, source_hash=digest)
        loaded.append(spec.version)
    db.commit()
    return loaded
