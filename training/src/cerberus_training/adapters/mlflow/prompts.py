"""MLflow prompt-registry adapter."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from cerberus_training.adapters.mlflow.client import (
    create_client,
    mlflow_module,
    wrap_error,
)
from cerberus_training.ports.tracking import TrackingError
from cerberus_training.ports.prompts import PromptRef

_PROMPT_EXPERIMENT_IDS_TAG_KEY = "_mlflow_experiment_ids"


def _template_text(template: object) -> str:
    if isinstance(template, str):
        return template
    try:
        return json.dumps(template, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(template)


class MlflowPrompts:
    """MLflow implementation of Guardian's PromptPort."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        tracking_uri: str | None = None,
    ) -> None:
        self._client = client if client is not None else create_client(tracking_uri)
        self._tracking_uri = tracking_uri

    def _experiment_id(self, experiment: str | None) -> str | None:
        if not experiment:
            return None
        experiment_info = self._client.get_experiment_by_name(experiment)
        if experiment_info is None:
            return None
        return str(experiment_info.experiment_id)

    def _ensure_experiment_link(
        self, prompt_name: str, experiment_id: str | None
    ) -> None:
        if not experiment_id:
            return
        try:
            prompt_info = self._client.get_prompt(prompt_name)
            existing = str(
                (getattr(prompt_info, "tags", None) or {}).get(
                    _PROMPT_EXPERIMENT_IDS_TAG_KEY, ""
                )
            )
            experiment_ids = [
                item.strip()
                for item in existing.strip(",").split(",")
                if item.strip()
            ]
            if experiment_id in experiment_ids:
                return
            experiment_ids.append(experiment_id)
            self._client.set_prompt_tag(
                prompt_name,
                _PROMPT_EXPERIMENT_IDS_TAG_KEY,
                f",{','.join(experiment_ids)},",
            )
        except Exception:  # pylint: disable=broad-exception-caught
            # The prompt itself is registered; experiment linking is best-effort.
            pass

    def _activate_experiment(self, experiment: str | None) -> None:
        if not experiment:
            return
        try:
            mlflow = mlflow_module()
            if self._tracking_uri:
                mlflow.set_tracking_uri(self._tracking_uri)
            mlflow.set_experiment(experiment)
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    def ensure_prompt(
        self,
        *,
        name: str,
        template: str,
        commit_message: str | None = None,
        tags: Mapping[str, str] | None = None,
        alias: str | None = None,
        experiment: str | None = None,
    ) -> PromptRef:
        try:
            digest = hashlib.sha256(template.encode("utf-8")).hexdigest()
            experiment_id = self._experiment_id(experiment)
            existing = self._client.load_prompt(name, allow_missing=True)
            if existing is not None and _template_text(getattr(existing, "template", "")) == template:
                version = int(getattr(existing, "version", 0))
                if alias:
                    self._client.set_prompt_alias(name, alias, version)
                self._ensure_experiment_link(name, experiment_id)
                return PromptRef(
                    name=name,
                    version=version,
                    template=template,
                    alias=alias,
                    sha256=digest,
                )
            self._activate_experiment(experiment)
            registered = self._client.register_prompt(
                name=name,
                template=template,
                commit_message=commit_message,
                tags=dict(tags) if tags else None,
            )
            version = int(str(registered.version))
            if alias:
                self._client.set_prompt_alias(name, alias, version)
            self._ensure_experiment_link(name, experiment_id)
            return PromptRef(
                name=name,
                version=version,
                template=template,
                alias=alias,
                sha256=digest,
            )
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("register MLflow prompt", exc) from exc

    def load_prompt(
        self,
        name: str,
        *,
        version: str | int | None = None,
        alias: str | None = None,
    ) -> PromptRef | None:
        try:
            if alias:
                loaded = self._client.get_prompt_version_by_alias(name, alias)
            else:
                loaded = self._client.load_prompt(
                    name, version=version, allow_missing=True
                )
            if loaded is None:
                return None
            template = _template_text(getattr(loaded, "template", ""))
            prompt_version = getattr(loaded, "version", version or "")
            return PromptRef(
                name=name,
                version=int(str(prompt_version)) if str(prompt_version).isdigit() else str(prompt_version),
                template=template,
                alias=alias,
                sha256=hashlib.sha256(template.encode("utf-8")).hexdigest(),
            )
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("load MLflow prompt", exc) from exc
