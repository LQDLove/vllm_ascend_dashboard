"""Image registry sources and permission-aware visibility for monitor views."""
from __future__ import annotations

from typing import Any

BLUE_SWR_REPO = (
    "swr.cn-north-12.myhuaweicloud.com/base_image/ascend-ci/vllm-ascend"
)
GREEN_HARBOR_REPO = "harbor.computing.lab.rnd.huawei.com/hisecr/vllm-ascend"
PUBLIC_MIRRORS = (
    ("quay", "quay.io", "quay.io/ascend/vllm-ascend"),
    ("daocloud", "DaoCloud 镜像", "m.daocloud.io/quay.io/ascend/vllm-ascend"),
    ("nju", "NJU 镜像", "quay.nju.edu.cn/ascend/vllm-ascend"),
)

_SOURCE_ORDER = {
    "blue_swr": 10,
    "green_harbor": 20,
    "atlas_swr": 30,
    "presmoke_swr": 35,
    "quay": 40,
    "daocloud": 50,
    "nju": 60,
}
_PUBLIC_HOSTS = {"quay.io", "m.daocloud.io", "quay.nju.edu.cn"}


def _host(repository: str) -> str:
    return repository.split("/", 1)[0].lower()


def _is_internal_repository(repository: str) -> bool:
    return _host(repository) not in _PUBLIC_HOSTS


def _source(
    key: str,
    label: str,
    repository: str,
    tag: str,
    *,
    internal: bool,
) -> dict[str, Any]:
    address = f"{repository}:{tag}"
    return {
        "key": key,
        "label": label,
        "visibility": "internal" if internal else "public",
        "internal": internal,
        "address": address,
        "pull_command": f"docker pull {address}",
        "tag": tag,
    }


def build_image_sources(
    image: dict[str, Any],
    *,
    include_internal: bool,
) -> list[dict[str, Any]]:
    tag = str(image.get("tag") or "").strip()
    if not tag:
        return []
    repositories = [
        str(repo).strip()
        for repo in (image.get("repositories") or [])
        if isinstance(repo, str) and repo.strip()
    ]
    sources: dict[str, dict[str, Any]] = {}
    blue_present = False
    presmoke_present = False
    for repository in repositories:
        if "-presmoke" in repository:
            presmoke_present = True
            sources["presmoke_swr"] = _source(
                "presmoke_swr",
                "预冒烟 SWR（-presmoke）",
                repository,
                tag,
                internal=True,
            )
            continue
        if BLUE_SWR_REPO in repository:
            blue_present = True
            sources["blue_swr"] = _source(
                "blue_swr",
                "蓝区 SWR",
                BLUE_SWR_REPO,
                tag,
                internal=True,
            )
        elif "/atlas_inference/vllm-ascend" in repository:
            sources["atlas_swr"] = _source(
                "atlas_swr",
                "SWR atlas_inference",
                repository,
                tag,
                internal=True,
            )
        elif _host(repository) in _PUBLIC_HOSTS:
            mirror = next(
                (
                    (source_key, label)
                    for source_key, label, canonical in PUBLIC_MIRRORS
                    if _host(canonical) == _host(repository)
                ),
                (f"repo-{len(sources)}", _host(repository)),
            )
            key, label = mirror
            sources[key] = _source(
                key,
                label,
                repository,
                tag,
                internal=False,
            )
        else:
            key = f"registry-{len(sources)}"
            sources[key] = _source(
                key,
                _host(repository),
                repository,
                tag,
                internal=_is_internal_repository(repository),
            )
    if blue_present:
        sources["green_harbor"] = _source(
            "green_harbor",
            "绿区 Harbor",
            GREEN_HARBOR_REPO,
            tag,
            internal=True,
        )
    if str(image.get("layer") or "").lower() == "nightly" and not presmoke_present:
        for key, label, repository in PUBLIC_MIRRORS:
            sources.setdefault(
                key,
                _source(key, label, repository, tag, internal=False),
            )
    visible = [
        source
        for source in sources.values()
        if include_internal or not source["internal"]
    ]
    visible.sort(key=lambda source: (_SOURCE_ORDER.get(source["key"], 100), source["label"]))
    for source in visible:
        source.pop("internal", None)
    return visible


def serialize_image_for_view(
    image: dict[str, Any],
    *,
    include_internal: bool,
) -> dict[str, Any]:
    result = dict(image)
    repositories = [
        str(repo)
        for repo in (image.get("repositories") or [])
        if isinstance(repo, str)
        and (include_internal or not _is_internal_repository(repo))
    ]
    stable_tag = image.get("stable_tag")
    result["repositories"] = repositories
    result["stable_refs"] = (
        [f"{repo}:{stable_tag}" for repo in repositories]
        if stable_tag
        else []
    )
    result["sources"] = build_image_sources(image, include_internal=include_internal)
    return result


def serialize_images_for_view(
    images: Any,
    *,
    include_internal: bool,
) -> list[dict[str, Any]]:
    if not isinstance(images, list):
        return []
    return [
        serialize_image_for_view(image, include_internal=include_internal)
        for image in images
        if isinstance(image, dict)
    ]


def public_stable_refs(tag: str | None) -> list[str]:
    if not tag:
        return []
    return [f"{repository}:{tag}" for _, _, repository in PUBLIC_MIRRORS]


def filter_smoke_binding(
    item: dict[str, Any],
    *,
    include_internal: bool,
) -> dict[str, Any]:
    result = dict(item)
    if not include_internal:
        tag = result.get("image_tag")
        public_refs = public_stable_refs(str(tag) if tag else None)
        result["image_ref"] = public_refs[0] if public_refs else None
        result["image_refs"] = public_refs
    return result
