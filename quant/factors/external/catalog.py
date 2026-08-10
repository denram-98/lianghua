"""外部候选因子目录及独立 Candidate Zoo 构建器。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

import yaml

from ..zoo import AlphaZoo, FactorDefinition
from .adapters import ADAPTERS

CANDIDATE_CATALOG_SCHEMA_VERSION = 4
CANDIDATE_LIFECYCLE_STATES = (
    "discovered",
    "imported",
    "computable",
    "validated",
    "bench_candidate",
    "admission_evaluated",
    "promoted",
    "archived",
)

_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_GIT_SHA = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def candidate_research_identity_sha256(
    snapshot: Mapping[str, Any],
    *,
    factor_refs: Iterable[str],
) -> str:
    """只冻结指定 Bench 因子及其来源；忽略隔离的其他草案。

    生命周期可以变化，但公式、参数、版本、上游 blob、适配器和所依赖来源
    都必须保持一致。
    """
    requested = tuple(sorted(set(map(str, factor_refs))))
    if not requested:
        raise ValueError("research identity factor_refs must not be empty")
    raw_factors = snapshot.get("factors")
    raw_sources = snapshot.get("sources")
    if not isinstance(raw_factors, list):
        raise ValueError("catalog snapshot factors must be a list")
    if not isinstance(raw_sources, list):
        raise ValueError("catalog snapshot sources must be a list")

    selected: list[dict[str, Any]] = []
    for raw in raw_factors:
        if not isinstance(raw, Mapping):
            raise ValueError("catalog snapshot factor must be a mapping")
        if str(raw.get("factor_ref", "")) not in requested:
            continue
        row = deepcopy(dict(raw))
        row.pop("lifecycle_status", None)
        row.pop("candidate_definition_hash", None)
        selected.append(row)
    found = tuple(sorted(str(row.get("factor_ref", "")) for row in selected))
    if found != requested:
        raise ValueError("catalog snapshot is missing scoped factor_refs")

    source_ids = {str(row.get("source_id", "")) for row in selected}
    sources: list[dict[str, Any]] = []
    for raw in raw_sources:
        if not isinstance(raw, Mapping):
            raise ValueError("catalog snapshot source must be a mapping")
        if str(raw.get("source_id", "")) in source_ids:
            sources.append(deepcopy(dict(raw)))
    if {str(row.get("source_id", "")) for row in sources} != source_ids:
        raise ValueError("catalog snapshot is missing scoped sources")

    payload = {
        "schema_version": snapshot.get("schema_version"),
        "sources": sorted(sources, key=lambda row: str(row["source_id"])),
        "factors": sorted(selected, key=lambda row: str(row["factor_ref"])),
    }
    return _sha256(payload)


def _require_keys(
    value: Mapping[str, Any],
    *,
    required: set[str],
    optional: set[str] = frozenset(),
    name: str,
) -> None:
    missing = sorted(required - set(value))
    extra = sorted(set(value) - required - optional)
    if missing:
        raise ValueError(f"{name} 缺少字段: {', '.join(missing)}")
    if extra:
        raise ValueError(f"{name} 包含未知字段: {', '.join(extra)}")


def _identifier(value: Any, *, name: str) -> str:
    result = str(value).strip()
    if not _ID.fullmatch(result):
        raise ValueError(f"{name} 必须是 lower_snake_case")
    return result


def _relative_path(value: Any, *, name: str) -> str:
    result = str(value).replace("\\", "/").strip()
    path = PurePosixPath(result)
    if not result or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{name} 必须是安全的相对路径")
    return result


def _github_repository(value: Any, *, name: str) -> str:
    repository = str(value).strip().rstrip("/")
    if not re.fullmatch(
        r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?",
        repository,
    ):
        raise ValueError(f"{name} 必须是 GitHub HTTPS 地址")
    return repository.removesuffix(".git")


def _git_sha(value: Any, *, name: str) -> str:
    result = str(value).strip().lower()
    if not _GIT_SHA.fullmatch(result):
        raise ValueError(f"{name} 必须是完整 40 位 Git SHA")
    return result


@dataclass(frozen=True)
class CandidateSource:
    source_id: str
    repository: str
    commit: str
    license: str
    license_path: str
    license_blob_sha: str
    notice_path: str
    notice_sha256: str
    observed_at: str

    @classmethod
    def from_mapping(
        cls,
        source_id: str,
        value: Mapping[str, Any],
    ) -> "CandidateSource":
        _require_keys(
            value,
            required={
                "repository",
                "commit",
                "license",
                "license_path",
                "license_blob_sha",
                "notice_path",
                "notice_sha256",
                "observed_at",
            },
            name=f"source {source_id}",
        )
        repository = _github_repository(
            value["repository"], name="外部来源 repository"
        )
        commit = _git_sha(value["commit"], name="外部来源 commit")
        license_name = str(value["license"]).strip()
        if not license_name:
            raise ValueError("外部来源 license 不能为空")
        observed_at = str(value["observed_at"]).strip()
        try:
            date.fromisoformat(observed_at)
        except ValueError as exc:
            raise ValueError("外部来源 observed_at 必须是 YYYY-MM-DD") from exc
        notice_sha256 = str(value["notice_sha256"]).strip().lower()
        if not _SHA256.fullmatch(notice_sha256):
            raise ValueError("notice_sha256 必须是 SHA-256")
        return cls(
            source_id=_identifier(source_id, name="source_id"),
            repository=repository,
            commit=commit,
            license=license_name,
            license_path=_relative_path(
                value["license_path"],
                name="license_path",
            ),
            license_blob_sha=_git_sha(
                value["license_blob_sha"],
                name="license_blob_sha",
            ),
            notice_path=_relative_path(
                value["notice_path"],
                name="notice_path",
            ),
            notice_sha256=notice_sha256,
            observed_at=observed_at,
        )

    def metadata(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "repository": self.repository,
            "commit": self.commit,
            "license": self.license,
            "license_path": self.license_path,
            "license_blob_sha": self.license_blob_sha,
            "notice_path": self.notice_path,
            "notice_sha256": self.notice_sha256,
            "observed_at": self.observed_at,
        }


@dataclass(frozen=True)
class CandidateAttribution:
    """某个因子文件声明的二级代码来源与许可证证据。"""

    name: str
    repository: str
    commit: str
    path: str
    blob_sha: str
    license: str
    license_path: str
    license_blob_sha: str

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CandidateAttribution":
        _require_keys(
            value,
            required={
                "name",
                "repository",
                "commit",
                "path",
                "blob_sha",
                "license",
                "license_path",
                "license_blob_sha",
            },
            name="secondary attribution",
        )
        name = str(value["name"]).strip()
        license_name = str(value["license"]).strip()
        if not name or not license_name:
            raise ValueError("secondary attribution name/license 不得为空")
        return cls(
            name=name,
            repository=_github_repository(
                value["repository"],
                name="secondary attribution repository",
            ),
            commit=_git_sha(
                value["commit"], name="secondary attribution commit"
            ),
            path=_relative_path(
                value["path"], name="secondary attribution path"
            ),
            blob_sha=_git_sha(
                value["blob_sha"], name="secondary attribution blob_sha"
            ),
            license=license_name,
            license_path=_relative_path(
                value["license_path"],
                name="secondary attribution license_path",
            ),
            license_blob_sha=_git_sha(
                value["license_blob_sha"],
                name="secondary attribution license_blob_sha",
            ),
        )

    def metadata(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class CandidateFactor:
    factor_id: str
    version: str
    output_column: str
    display_name: str
    description: str
    family: str
    direction: str
    source_id: str
    upstream_id: str
    upstream_path: str
    upstream_blob_sha: str
    formula_reference: str
    secondary_attributions: tuple[CandidateAttribution, ...]
    required_columns: tuple[str, ...]
    data_dependencies: tuple[str, ...]
    parameters: Mapping[str, Any]
    adapter: str | None
    proposed_adapter: str | None
    proposed_version: str | None
    requires_pit: bool
    cross_sectional_context: str
    review_blockers: tuple[str, ...]
    lifecycle_status: str
    hypothesis_mode: str
    allowed_in_strategy: bool

    @property
    def factor_ref(self) -> str:
        return f"{self.factor_id}@{self.version}"

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CandidateFactor":
        _require_keys(
            value,
            required={
                "factor_id",
                "version",
                "output_column",
                "display_name",
                "description",
                "family",
                "direction",
                "source_id",
                "upstream_id",
                "upstream_path",
                "upstream_blob_sha",
                "formula_reference",
                "secondary_attributions",
                "required_columns",
                "data_dependencies",
                "parameters",
                "adapter",
                "proposed_adapter",
                "proposed_version",
                "requires_pit",
                "cross_sectional_context",
                "review_blockers",
                "lifecycle_status",
                "hypothesis_mode",
                "allowed_in_strategy",
            },
            name="candidate factor",
        )
        factor_id = _identifier(value["factor_id"], name="factor_id")
        if not factor_id.startswith("external_"):
            raise ValueError("外部候选 factor_id 必须以 external_ 开头")
        version = str(value["version"]).strip()
        if not _SEMVER.fullmatch(version):
            raise ValueError("外部候选 version 必须是 SemVer")
        lifecycle = str(value["lifecycle_status"]).strip()
        if lifecycle not in CANDIDATE_LIFECYCLE_STATES:
            raise ValueError(f"未知候选生命周期状态: {lifecycle}")
        raw_adapter = value["adapter"]
        adapter = None if raw_adapter is None else str(raw_adapter).strip()
        if adapter is not None and adapter not in ADAPTERS:
            raise ValueError(f"未批准的本地候选适配器: {adapter}")
        raw_proposed_adapter = value["proposed_adapter"]
        proposed_adapter = (
            None
            if raw_proposed_adapter is None
            else str(raw_proposed_adapter).strip()
        )
        if proposed_adapter is not None and proposed_adapter not in ADAPTERS:
            raise ValueError(f"未知拟绑定候选适配器: {proposed_adapter}")
        raw_proposed_version = value["proposed_version"]
        proposed_version = (
            None
            if raw_proposed_version is None
            else str(raw_proposed_version).strip()
        )
        if proposed_version is not None and not _SEMVER.fullmatch(
            proposed_version
        ):
            raise ValueError("proposed_version 必须是 SemVer")
        if adapter is not None and (
            proposed_adapter is not None or proposed_version is not None
        ):
            raise ValueError("已绑定适配器的因子不得保留 proposed_* 字段")
        if (proposed_adapter is None) != (proposed_version is None):
            raise ValueError("proposed_adapter/proposed_version 必须同时设置")
        if adapter is None and lifecycle not in {"discovered", "imported"}:
            raise ValueError(
                "进入 computable 及后续状态前必须提供本地适配器"
            )
        blob_sha = str(value["upstream_blob_sha"]).strip().lower()
        if not _GIT_SHA.fullmatch(blob_sha):
            raise ValueError("upstream_blob_sha 必须是完整 Git blob SHA")
        allowed = bool(value["allowed_in_strategy"])
        if allowed:
            raise ValueError("外部目录不得授权候选因子进入正式策略")
        hypothesis_mode = str(value["hypothesis_mode"]).strip()
        if hypothesis_mode not in {"retrospective", "prospective"}:
            raise ValueError("hypothesis_mode 必须是 retrospective/prospective")
        raw_attributions = value["secondary_attributions"]
        if not isinstance(raw_attributions, list):
            raise ValueError("secondary_attributions 必须是列表")
        attributions = tuple(
            CandidateAttribution.from_mapping(item)
            for item in raw_attributions
        )
        attribution_keys = [
            (item.repository, item.commit, item.path)
            for item in attributions
        ]
        if len(attribution_keys) != len(set(attribution_keys)):
            raise ValueError("secondary_attributions 存在重复来源")
        raw_blockers = value["review_blockers"]
        if not isinstance(raw_blockers, list):
            raise ValueError("review_blockers 必须是列表")
        review_blockers = tuple(
            dict.fromkeys(
                _identifier(item, name="review_blocker")
                for item in raw_blockers
            )
        )
        adapter_blockers = {
            "local_adapter_missing",
            "local_adapter_binding_pending",
        }
        if adapter is None and not adapter_blockers.intersection(review_blockers):
            raise ValueError(
                "未绑定本地适配器时必须记录 missing/binding_pending"
            )
        if lifecycle not in {"discovered", "imported"} and review_blockers:
            raise ValueError("computable 及后续状态不得保留 review_blockers")
        requires_pit = bool(value["requires_pit"])
        cross_sectional_context = str(
            value["cross_sectional_context"]
        ).strip()
        if cross_sectional_context not in {
            "none",
            "same_day_pit_membership",
        }:
            raise ValueError(
                "cross_sectional_context 必须是 "
                "none/same_day_pit_membership"
            )
        required_columns = tuple(
            dict.fromkeys(map(str, value["required_columns"]))
        )
        data_dependencies = tuple(
            dict.fromkeys(map(str, value["data_dependencies"]))
        )
        if cross_sectional_context == "same_day_pit_membership":
            if not requires_pit:
                raise ValueError("PIT 横截面上下文必须设置 requires_pit=true")
            if "candidate_pit_member" not in required_columns:
                raise ValueError("PIT 横截面上下文缺少 candidate_pit_member")
            if "pit_universe_membership" not in data_dependencies:
                raise ValueError("PIT 横截面上下文缺少 membership 数据依赖")
        return cls(
            factor_id=factor_id,
            version=version,
            output_column=_identifier(
                value["output_column"],
                name="output_column",
            ),
            display_name=str(value["display_name"]).strip(),
            description=str(value["description"]).strip(),
            family=str(value["family"]).strip(),
            direction=str(value["direction"]).strip(),
            source_id=_identifier(value["source_id"], name="source_id"),
            upstream_id=str(value["upstream_id"]).strip(),
            upstream_path=_relative_path(
                value["upstream_path"],
                name="upstream_path",
            ),
            upstream_blob_sha=blob_sha,
            formula_reference=str(value["formula_reference"]).strip(),
            secondary_attributions=attributions,
            required_columns=required_columns,
            data_dependencies=data_dependencies,
            parameters=dict(value["parameters"]),
            adapter=adapter,
            proposed_adapter=proposed_adapter,
            proposed_version=proposed_version,
            requires_pit=requires_pit,
            cross_sectional_context=cross_sectional_context,
            review_blockers=review_blockers,
            lifecycle_status=lifecycle,
            hypothesis_mode=hypothesis_mode,
            allowed_in_strategy=allowed,
        )

    def definition(self) -> FactorDefinition:
        if self.adapter is None:
            raise ValueError(
                f"{self.factor_ref} 尚无本地适配器，不能进入 Candidate Zoo"
            )
        return FactorDefinition(
            factor_id=self.factor_id,
            version=self.version,
            output_column=self.output_column,
            display_name=self.display_name,
            description=self.description,
            family=self.family,
            direction=self.direction,
            required_columns=self.required_columns,
            data_dependencies=self.data_dependencies,
            parameters=self.parameters,
            calculator=ADAPTERS[self.adapter],
            requires_pit=self.requires_pit,
            standardize=False,
        )

    def metadata(self) -> dict[str, Any]:
        payload = {
            "factor_ref": self.factor_ref,
            "output_column": self.output_column,
            "display_name": self.display_name,
            "description": self.description,
            "family": self.family,
            "direction": self.direction,
            "source_id": self.source_id,
            "upstream_id": self.upstream_id,
            "upstream_path": self.upstream_path,
            "upstream_blob_sha": self.upstream_blob_sha,
            "formula_reference": self.formula_reference,
            "secondary_attributions": [
                item.metadata() for item in self.secondary_attributions
            ],
            "required_columns": list(self.required_columns),
            "data_dependencies": list(self.data_dependencies),
            "parameters": dict(self.parameters),
            "adapter": self.adapter,
            "proposed_adapter": self.proposed_adapter,
            "proposed_version": self.proposed_version,
            "requires_pit": self.requires_pit,
            "cross_sectional_context": self.cross_sectional_context,
            "review_blockers": list(self.review_blockers),
            "lifecycle_status": self.lifecycle_status,
            "hypothesis_mode": self.hypothesis_mode,
            "allowed_in_strategy": self.allowed_in_strategy,
        }
        payload["candidate_definition_hash"] = _sha256(payload)
        return payload


@dataclass(frozen=True)
class ExternalFactorCatalog:
    path: Path
    sources: Mapping[str, CandidateSource]
    factors: tuple[CandidateFactor, ...]

    def __post_init__(self) -> None:
        refs = [factor.factor_ref for factor in self.factors]
        if len(set(refs)) != len(refs):
            raise ValueError("外部目录存在重复 factor_ref")
        aliases = [factor.output_column for factor in self.factors]
        if len(set(aliases)) != len(aliases):
            raise ValueError("外部目录存在重复 output_column")
        unknown = sorted(
            {factor.source_id for factor in self.factors} - set(self.sources)
        )
        if unknown:
            raise ValueError("候选引用未知来源: " + ", ".join(unknown))
        for source in self.sources.values():
            notice = (self.path.parent / source.notice_path).resolve()
            root = self.path.parent.resolve()
            if root not in notice.parents or not notice.is_file():
                raise ValueError(
                    f"{source.source_id} notice_path 不存在或越界"
                )
            if not _SHA256.fullmatch(source.notice_sha256):
                raise ValueError(
                    f"{source.source_id} notice_sha256 必须是 SHA-256"
                )
            actual_notice_sha = hashlib.sha256(notice.read_bytes()).hexdigest()
            if actual_notice_sha != source.notice_sha256:
                raise ValueError(
                    f"{source.source_id} NOTICE 内容与 notice_sha256 不一致"
                )

    @property
    def factor_refs(self) -> tuple[str, ...]:
        return tuple(sorted(factor.factor_ref for factor in self.factors))

    @property
    def computable_factor_refs(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                factor.factor_ref
                for factor in self.factors
                if factor.adapter is not None
                and factor.lifecycle_status
                not in {"discovered", "imported", "archived"}
            )
        )

    def selected(
        self,
        factor_refs: Iterable[str] | None = None,
    ) -> tuple[CandidateFactor, ...]:
        by_ref = {factor.factor_ref: factor for factor in self.factors}
        requested = (
            list(self.factor_refs)
            if factor_refs is None
            else list(dict.fromkeys(map(str, factor_refs)))
        )
        unknown = sorted(set(requested) - set(by_ref))
        if unknown:
            raise KeyError("未登记外部候选: " + ", ".join(unknown))
        return tuple(by_ref[reference] for reference in requested)

    def build_zoo(
        self,
        factor_refs: Iterable[str] | None = None,
    ) -> AlphaZoo:
        selected_refs = (
            self.computable_factor_refs
            if factor_refs is None
            else factor_refs
        )
        return AlphaZoo(
            factor.definition() for factor in self.selected(selected_refs)
        )

    def snapshot(self) -> dict[str, Any]:
        sources = [
            self.sources[source_id].metadata()
            for source_id in sorted(self.sources)
        ]
        factors = [
            factor.metadata()
            for factor in sorted(self.factors, key=lambda row: row.factor_ref)
        ]
        payload = {
            "schema_version": CANDIDATE_CATALOG_SCHEMA_VERSION,
            "sources": sources,
            "factors": factors,
        }
        payload["catalog_hash"] = _sha256(payload)
        return payload


def load_external_factor_catalog(
    path: str | Path,
) -> ExternalFactorCatalog:
    catalog_path = Path(path)
    raw = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("外部因子目录必须是 YAML mapping")
    _require_keys(
        raw,
        required={"schema_version", "sources", "factors"},
        name="external factor catalog",
    )
    if raw["schema_version"] != CANDIDATE_CATALOG_SCHEMA_VERSION:
        raise ValueError("不支持的外部因子目录 schema_version")
    if not isinstance(raw["sources"], Mapping):
        raise ValueError("sources 必须是 mapping")
    if not isinstance(raw["factors"], list):
        raise ValueError("factors 必须是 list")
    sources = {
        str(source_id): CandidateSource.from_mapping(
            str(source_id),
            value,
        )
        for source_id, value in raw["sources"].items()
    }
    factors = tuple(
        CandidateFactor.from_mapping(value) for value in raw["factors"]
    )
    return ExternalFactorCatalog(
        path=catalog_path,
        sources=sources,
        factors=factors,
    )


def build_external_candidate_zoo(
    path: str | Path,
    factor_refs: Iterable[str] | None = None,
) -> AlphaZoo:
    """从显式白名单目录构建与正式 Zoo 隔离的 Candidate Zoo。"""
    return load_external_factor_catalog(path).build_zoo(factor_refs)
