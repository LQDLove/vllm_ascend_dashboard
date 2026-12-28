"""Resolve live ARC pools against the static Karmada route inventory."""

from __future__ import annotations

from typing import Any

from resource_dashboard.cluster_inventory import load_inventory


def inventory_routes() -> list[dict[str, Any]]:
    routes = load_inventory().get("repositories") or []
    return [route for route in routes if isinstance(route, dict)]


def route_identifiers(route: dict[str, Any]) -> set[str]:
    identifiers: set[str] = set()
    for key in ("label", "scale_set_name"):
        value = route.get(key)
        if value:
            identifiers.add(str(value).lower())
    for key in ("labels", "aliases"):
        for value in route.get(key) or []:
            if value:
                identifiers.add(str(value).lower())
    return identifiers


def _route_index() -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for route in inventory_routes():
        repository = str(route.get("repository") or "")
        if not repository:
            continue
        for identifier in route_identifiers(route):
            index.setdefault(identifier, set()).add(repository)
    return index


def _identifiers_for_pool(pool: dict[str, Any]) -> set[str]:
    identifiers: set[str] = set()
    for key in ("pool_name", "scale_set_name", "runner_scale_set_name"):
        value = pool.get(key)
        if value:
            identifiers.add(str(value).lower())
    for value in pool.get("labels") or []:
        if value:
            identifiers.add(str(value).lower())
    return identifiers


def _resolve_repository(identifiers: set[str], index: dict[str, set[str]]) -> str | None:
    repositories: set[str] = set()
    for identifier in identifiers:
        repositories.update(index.get(identifier, set()))
        # Scale set names often append "-fed-2"/"-feds-16" or a cluster suffix
        # to a registered runs-on label. Prefix matching is only used when the
        # exact identifiers do not resolve.
        if len(identifier) < 8:
            continue
        for known, known_repositories in index.items():
            if len(known) < 8:
                continue
            if identifier.startswith(known) or known.startswith(identifier):
                repositories.update(known_repositories)
    if len(repositories) == 1:
        return next(iter(repositories))
    return None


def apply_inventory_attribution(
    instances: list[dict[str, Any]],
    pools: list[dict[str, Any]],
) -> None:
    """Fill repository attribution for pools/runners missing ARC labels."""

    index = _route_index()
    if not index:
        return
    pool_repositories: dict[str, str] = {}
    for pool in pools:
        repository = pool.get("repository")
        if not repository:
            repository = _resolve_repository(_identifiers_for_pool(pool), index)
            if repository:
                pool["repository"] = repository
        if repository:
            pool_repositories[str(pool.get("pool_id"))] = str(repository)

    for instance in instances:
        if instance.get("repository"):
            continue
        repository = pool_repositories.get(str(instance.get("pool_id")))
        if not repository:
            identifiers = {
                str(instance.get(key) or "").lower()
                for key in ("pool_name", "scale_set_name")
                if instance.get(key)
            }
            identifiers.update(
                str(label).lower() for label in instance.get("runner_labels") or [] if label
            )
            repository = _resolve_repository(identifiers, index)
        if repository:
            instance["repository"] = repository


def match_job_targets(
    runner_labels: list[str] | None,
    repository: str | None = None,
) -> tuple[list[str], list[str]]:
    """Return the inventory clusters/chips that accept a job's labels."""

    labels = {str(label).lower() for label in (runner_labels or []) if label}
    if not labels:
        return [], []
    clusters: set[str] = set()
    chips: set[str] = set()
    for route in inventory_routes():
        route_repository = str(route.get("repository") or "")
        if repository and route_repository and route_repository != repository:
            continue
        if labels & route_identifiers(route):
            clusters.update(str(item) for item in route.get("target_clusters") or [])
            chips.update(str(item) for item in route.get("chip_types") or [])
    return sorted(clusters), sorted(chips)
